#!/usr/bin/env python3
"""Offline PageQuay migration. Run --help for export/restore instructions."""

import argparse
import hashlib
import json
import os
import platform
import plistlib
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

LABEL = "local.pagequay.gateway"
PLIST = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
SKIP = {
    ".git",
    ".venv",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".data",
    "data",
    "profiles",
    "artifacts",
    "backups",
    "rollback",
    "dist",
    ".env",
}


def run(args, **kwargs):
    return subprocess.run([str(arg) for arg in args], check=True, **kwargs)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def inside(path, parent):
    return path == parent or parent in path.parents


def inventory(root):
    result = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            result[relative] = {"link": os.readlink(path)}
        elif path.is_file():
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
            result[relative] = {"sha256": digest.hexdigest()}
        elif not path.is_dir():
            raise RuntimeError(f"Fichier spécial non transférable : {path}")
    return result


def private_tree(root):
    for path in [root, *root.rglob("*")]:
        if not path.is_symlink():
            path.chmod(0o700 if path.is_dir() or path.stat().st_mode & 0o111 else 0o600)


def database_check(root):
    db = root / "pagequay.sqlite3"
    require(db.is_file(), "Base pagequay.sqlite3 introuvable.")
    with sqlite3.connect(db.as_uri() + "?mode=ro", uri=True) as connection:
        require(
            connection.execute("PRAGMA quick_check").fetchall() == [("ok",)],
            "Échec du contrôle SQLite.",
        )


PROFILE_MARKERS = {"SingletonLock", "SingletonSocket", "SingletonCookie", "RunningChromeVersion"}


def source_settings(args):
    default = Path(__file__).resolve().parents[1]
    config_source = (args.source or default).resolve()
    service_env = {}
    if PLIST.exists():
        service = plistlib.loads(PLIST.read_bytes())
        config_source = Path(service.get("WorkingDirectory", config_source))
        service_env = service.get("EnvironmentVariables", {})
    if args.config_source:
        config_source = args.config_source.resolve()
        service_env = {}
    source = (args.source or config_source).resolve()
    python = config_source / ".venv/bin/python"
    require(python.exists(), f"Environnement Python absent : {python}")
    env = os.environ.copy()
    if PLIST.exists() and not args.config_source:
        # Un réglage expérimental du terminal ne doit pas choisir une autre base.
        env = {k: v for k, v in env.items() if not k.startswith("PQ_")}
        env.pop("PYTHONPATH", None)
    env.update(service_env)
    settings = json.loads(
        subprocess.check_output(
            [
                str(python),
                "-B",
                "-c",
                "from pagequay.settings import Settings; print(Settings().model_dump_json())",
            ],
            cwd=config_source,
            env=env,
            text=True,
        )
    )
    data = Path(settings["data_dir"]).expanduser()
    if not data.is_absolute():
        data = config_source / data
    data = data.resolve()
    obscura = settings.get("obscura_executable")
    if obscura:
        obscura = (config_source / Path(obscura).expanduser()).resolve()
        require(obscura.is_file() and os.access(obscura, os.X_OK), "Binaire Obscura absent.")
    elif "obscura_executable" in settings:
        found = shutil.which("obscura", path=service_env.get("PATH", env.get("PATH")))
        obscura = Path(found).resolve() if found else None
    return source, config_source, data, settings, obscura


def copy_installed_code(source, destination, obscura, *, full_source=False):
    if full_source:
        shutil.copytree(
            source,
            destination,
            symlinks=True,
            ignore=shutil.ignore_patterns(*SKIP, "*.egg-info", "*.log", "*.sqlite3*"),
        )
    else:
        destination.mkdir()
        for name in ("pyproject.toml", "uv.lock"):
            shutil.copy2(source / name, destination / name)
        shutil.copytree(
            source / "src/pagequay",
            destination / "src/pagequay",
            symlinks=True,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
    require(
        not any(p.is_symlink() for p in destination.rglob("*")), "Lien dans le code à exporter."
    )
    scripts = destination / "scripts"
    scripts.mkdir(exist_ok=True)
    shutil.copy2(__file__, scripts / "migrate_macos.py")
    if obscura:
        (destination / "bin").mkdir(exist_ok=True)
        shutil.copy2(obscura, destination / "bin/obscura")


def data_links(data):
    for p in data.rglob("*"):
        if p.is_symlink():
            parts = p.relative_to(data).parts
            require(
                len(parts) == 3 and parts[0] == "profiles" and parts[2] in PROFILE_MARKERS,
                f"Lien de données inattendu : {p.relative_to(data)}",
            )


def active_jobs(data):
    db = data / "pagequay.sqlite3"
    require(db.is_file(), "Base PageQuay absente.")
    with sqlite3.connect(db.as_uri() + "?mode=ro", uri=True) as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE status IN ('queued','running','waiting_for_human')"
        ).fetchone()[0]


def manifest_write(target):
    (target / "manifest.json").write_text(
        json.dumps({"format": 1, "files": inventory(target)}, indent=2) + "\n"
    )
    (target / "manifest.json").chmod(0o600)


def manifest_check(bundle):
    manifest = json.loads((bundle / "manifest.json").read_text())
    require(manifest["format"] == 1, "Format d'export inconnu.")
    actual = inventory(bundle)
    actual.pop("manifest.json", None)
    require(actual == manifest["files"], "Export altéré ou incomplet : contrôle SHA-256 refusé.")


def prepare_kit(args):
    source, _, data, settings, obscura = source_settings(args)
    target = args.bundle.resolve()
    require(
        not target.exists() and not inside(target, data) and not inside(target, source),
        "Choisir un nouveau répertoire hors du runtime et des données.",
    )
    data_links(data)
    saved = data / "local-api.json"
    ports = json.loads(saved.read_text()) if saved.exists() else {}
    summary = {
        "kind": "pagequay-preparation",
        "platform": platform.machine(),
        "admin_port": ports.get("admin_port") or settings["port"],
        "api_port": ports.get("api_port") or settings["api_port"],
        "browser_channel": settings["browser_channel"],
        "obscura": bool(obscura),
        "active_jobs_at_inspection": active_jobs(data),
        "data_bytes_at_inspection": sum(
            p.stat().st_size for p in data.rglob("*") if not p.is_symlink() and p.is_file()
        ),
    }
    target.mkdir(mode=0o700, parents=True)
    copy_installed_code(source, target / "code", obscura)
    (target / "preparation.json").write_text(json.dumps(summary, indent=2) + "\n")
    guide = Path(__file__).resolve().parents[1] / "docs/MIGRATION_MACOS.md"
    if guide.is_file():
        shutil.copy2(guide, target / "MIGRATION_MACOS.md")
    private_tree(target)
    manifest_write(target)
    print(f"Kit de préparation créé : {target}")


def check_target(args):
    bundle = args.bundle.resolve()
    manifest_check(bundle)
    info = json.loads((bundle / "preparation.json").read_text())
    require(info.get("kind") == "pagequay-preparation", "Kit de préparation requis.")
    runtime = Path.home() / "Library/Application Support/PageQuayService"
    data = runtime.with_name("PageQuay")

    def port_free(port):
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                return False
            return True

    checks = {
        "arm64": platform.machine() == "arm64",
        "uv": bool(shutil.which("uv")),
        "session_gui": subprocess.run(
            ["launchctl", "print", f"gui/{os.getuid()}"], capture_output=True
        ).returncode
        == 0,
        "service_absent": subprocess.run(
            ["launchctl", "print", f"gui/{os.getuid()}/{LABEL}"], capture_output=True
        ).returncode
        != 0,
        "destinations_libres": all(not os.path.lexists(p) for p in (runtime, data, PLIST)),
        "port_admin_libre": port_free(info["admin_port"]),
        "port_api_libre": port_free(info["api_port"]),
    }
    if info["browser_channel"] == "chrome":
        checks["chrome"] = Path("/Applications/Google Chrome.app").is_dir()
    free = shutil.disk_usage(Path.home()).free
    print(
        json.dumps(
            {
                "controles": checks,
                "octets_libres": free,
                "octets_donnees_source": info["data_bytes_at_inspection"],
            },
            indent=2,
        )
    )
    require(all(checks.values()), "Préparation cible à compléter avant la bascule.")
    require(free > info["data_bytes_at_inspection"], "Espace insuffisant pour les données.")


def export_bundle(args):
    source, config_source, data, settings, obscura = source_settings(args)
    target = args.bundle.resolve()
    require(not target.exists(), f"Destination déjà présente : {target}")
    require(
        not inside(target, source) and not inside(target, data),
        "Le dossier d'export doit être hors du dépôt et des données.",
    )
    require((source / "uv.lock").is_file(), "Source PageQuay invalide.")
    require(data.is_dir(), f"Données absentes : {data}")
    data_links(data)
    require(active_jobs(data) == 0, "Jobs actifs : différer l’export avant l’arrêt du service.")
    domain = f"gui/{os.getuid()}/{LABEL}"
    loaded = subprocess.run(["launchctl", "print", domain], capture_output=True).returncode == 0
    if loaded:
        run(["launchctl", "bootout", domain])
    # Refuse a foreground instance or a browser still using the data directory.
    for _ in range(15):
        opened = subprocess.run(
            ["/usr/sbin/lsof", "-t", "+D", str(data)], capture_output=True, text=True
        )
        require(opened.returncode in (0, 1), "Impossible de vérifier les fichiers ouverts.")
        if not opened.stdout.strip():
            break
        time.sleep(1)
    require(
        not opened.stdout.strip(),
        "Données encore utilisées : arrêter les instances foreground et Chromium, puis réessayer.",
    )
    print(f"Export : code {source}, configuration {config_source}, données {data}", flush=True)
    target.mkdir(mode=0o700, parents=True)
    try:
        copy_installed_code(source, target / "code", obscura, full_source=args.source is not None)
        if obscura:
            settings["obscura_executable"] = "bin/obscura"
        shutil.copytree(data, target / "data", symlinks=True)
        configuration = config_source / ".env"
        if configuration.exists():
            shutil.copy2(configuration, target / "config.env")
        (target / "settings.json").write_text(json.dumps(settings, indent=2) + "\n")
        database_check(target / "data")
        private_tree(target)
        manifest_write(target)
    except Exception:
        print(f"Export incomplet conservé pour diagnostic : {target}", file=sys.stderr)
        raise
    print(
        f"Export terminé : {target}\nCopier ce dossier privé en entier sur le nouveau Mac. "
        "L'ancien service reste arrêté ; son LaunchAgent reste installé."
    )


def restore_bundle(args):
    require(platform.machine() == "arm64", "Utiliser un terminal ARM64 natif, hors Rosetta.")
    require(shutil.which("uv"), "Installer uv avant la restauration (voir le guide de migration).")
    bundle = args.bundle.resolve()
    require(not (bundle / "preparation.json").exists(), "Kit sans données : export à froid requis.")
    manifest_check(bundle)
    runtime = Path.home() / "Library/Application Support/PageQuayService"
    data = Path.home() / "Library/Application Support/PageQuay"
    for path in (runtime, data, PLIST):
        require(
            not path.exists() and not path.is_symlink(),
            f"Restauration refusée, destination existante : {path}",
        )
    domain = f"gui/{os.getuid()}"
    require(
        subprocess.run(["launchctl", "print", domain + "/" + LABEL], capture_output=True).returncode
        != 0,
        "Service déjà chargé.",
    )
    run(["launchctl", "print", domain], stdout=subprocess.DEVNULL)
    settings = json.loads((bundle / "settings.json").read_text())
    settings["data_dir"] = str(data)
    if settings.get("obscura_executable"):
        binary = Path("bin") / Path(settings["obscura_executable"]).name
        require((bundle / "code" / binary).is_file(), "Binaire Obscura absent de l’export.")
        settings["obscura_executable"] = str(runtime / binary)
    if args.tailnet_host:
        require(
            "/" not in args.tailnet_host and "*" not in args.tailnet_host,
            "Fournir uniquement le hostname Tailscale exact.",
        )
        settings["allowed_hosts"] = ["127.0.0.1", "localhost", args.tailnet_host]
    else:
        settings["allowed_hosts"] = ["127.0.0.1", "localhost"]
    if settings.get("browser_channel") == "chrome":
        require(
            Path("/Applications/Google Chrome.app").exists(),
            "La configuration utilise Chrome : installer Chrome avant de restaurer.",
        )
    require(not (bundle / "data").is_symlink(), "Dossier de données symbolique refusé.")
    require(not (bundle / "code").is_symlink(), "Dossier de code symbolique refusé.")
    # Reject unsafe code links; Chromium's stale Singleton links are removed below.
    require(
        not any(p.is_symlink() for p in (bundle / "code").rglob("*")),
        "Le code contient des liens symboliques ; utiliser un export sans liens de code.",
    )
    data_links(bundle / "data")
    shutil.copytree(bundle / "code", runtime)
    shutil.copytree(bundle / "data", data, symlinks=True)
    for profile in (data / "profiles").glob("*"):
        if profile.is_dir() and not profile.is_symlink():
            for name in PROFILE_MARKERS:
                lock = profile / name
                if lock.is_symlink() or lock.is_file():
                    lock.unlink()
    require(
        not any(p.is_symlink() for p in data.rglob("*")),
        "Liens symboliques inattendus dans les données restaurées ; vérifier avant de relancer.",
    )
    original = (bundle / "config.env").read_text() if (bundle / "config.env").exists() else ""
    lines = [original, "\n# Configuration effective adaptée par la migration"]
    for key, value in settings.items():
        if value is None:
            continue
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        lines.append(f"PQ_{key.upper()}={json.dumps(text, ensure_ascii=False)}")
    (runtime / ".env").write_text("\n".join(lines) + "\n")
    private_tree(runtime)
    private_tree(data)
    database_check(data)
    clean_env = {k: v for k, v in os.environ.items() if not k.startswith("PQ_")}
    clean_env["UV_PROJECT_ENVIRONMENT"] = str(runtime / ".venv")
    run(
        ["uv", "sync", "--frozen", "--extra", "dev", "--python", "3.14"], cwd=runtime, env=clean_env
    )
    python = runtime / ".venv/bin/python"
    architecture = subprocess.check_output(
        [str(python), "-c", "import platform; print(platform.machine())"], text=True
    )
    require(architecture.strip() == "arm64", "Python installé n'est pas ARM64.")
    run([runtime / ".venv/bin/playwright", "install", "chromium"], cwd=runtime, env=clean_env)
    run([runtime / ".venv/bin/pq", "doctor"], cwd=runtime, env=clean_env)
    logs = data / "logs"
    logs.mkdir(mode=0o700, exist_ok=True)
    for name in ("launchd.out.log", "launchd.err.log"):
        (logs / name).touch(mode=0o600, exist_ok=True)
        (logs / name).chmod(0o600)
    agent = {
        "Label": LABEL,
        "ProgramArguments": [str(python), "-m", "pagequay.cli", "serve"],
        "WorkingDirectory": str(runtime),
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "ThrottleInterval": 30,
        "LimitLoadToSessionType": "Aqua",
        "Umask": 0o077,
        "StandardOutPath": str(logs / "launchd.out.log"),
        "StandardErrorPath": str(logs / "launchd.err.log"),
    }
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    with PLIST.open("xb") as stream:
        plistlib.dump(agent, stream)
    PLIST.chmod(0o600)
    run(["plutil", "-lint", PLIST])
    run(["launchctl", "bootstrap", domain, PLIST])
    # Read the port stored in SQLite as well as .env, like the production CLI.
    ports = subprocess.check_output(
        [
            str(python),
            "-c",
            "from pagequay.settings import Settings; "
            "from pagequay.local_access import load_local_port; "
            "s=load_local_port(Settings()); print(s.port, s.api_port)",
        ],
        cwd=runtime,
        env=clean_env,
        text=True,
    ).strip()
    admin_port, api_port = map(int, ports.split())
    url = f"http://127.0.0.1:{api_port}"
    for _ in range(30):
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                url + "/health/ready", timeout=1
            ) as response:
                if response.status == 200:
                    print(
                        f"Restauration terminée. Console : http://127.0.0.1:{admin_port}/admin\n"
                        "Démarrage automatique à l'ouverture de session installé.\n"
                        "Tailscale Serve reste à configurer sur ce Mac."
                    )
                    return
        except OSError:
            pass
        time.sleep(1)
    raise RuntimeError(
        f"Service non prêt : consulter {logs}. Installation conservée pour diagnostic."
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser("export", help="Arrêter le service et créer un dossier privé")
    prepare = commands.add_parser(
        "prepare", help="Préparer le code installé sans arrêter le service"
    )
    for command in (export, prepare):
        command.add_argument("bundle", type=Path)
        command.add_argument("--source", type=Path, help="Autre source que le runtime configuré")
        command.add_argument("--config-source", type=Path, help="Autre configuration et venv")
    target = commands.add_parser(
        "check-target", help="Vérifier le Mac de destination sans installer"
    )
    target.add_argument("bundle", type=Path)
    restore = commands.add_parser("restore", help="Restaurer sur un nouveau Mac ARM64 vierge")
    restore.add_argument("bundle", type=Path)
    restore.add_argument("--tailnet-host", help="Nouveau hostname exact, sans https:// ni port")
    args = parser.parse_args()
    os.umask(0o077)
    require(sys.platform == "darwin", "Ce script cible macOS.")
    require(os.geteuid() != 0, "Exécuter avec le compte utilisateur, sans sudo.")
    if args.command == "prepare":
        prepare_kit(args)
    elif args.command == "check-target":
        check_target(args)
    elif args.command == "export":
        export_bundle(args)
    else:
        restore_bundle(args)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        print(f"Migration interrompue : {error}", file=sys.stderr)
        sys.exit(1)
