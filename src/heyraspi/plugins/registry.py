"""Instalación local del primer paquete aprobado; no descarga código."""

import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from heyraspi.plugins.host import PluginHost


class TimerRegistry:
    def __init__(self, directory: Path):
        self.data = directory.resolve()
        self.root = self.data / "plugins"
        self.active = self.root / "temporizador"
        self.retired = self.root / ".retired-temporizador"

    def verify_paths(self) -> None:
        if self.root.resolve() != self.root or any(
            item.resolve() != item for item in (self.active, self.retired)
        ):
            raise ValueError("Las rutas del plugin deben estar dentro de sus datos locales")

    @property
    def installed(self) -> bool:
        return (self.active / "plugin.toml").is_file()

    def install(self) -> bool:
        self.verify_paths()
        if self.installed:
            return False
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.retired.is_dir():
            PluginHost(self.retired).manifest()
            self.retired.rename(self.active)
        else:
            with TemporaryDirectory(dir=self.root) as temporary:
                package = Path(temporary) / "temporizador"
                shutil.copytree(
                    PluginHost().path,
                    package,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
                )
                PluginHost(package).manifest()
                package.rename(self.active)
        return True

    def remove(self) -> bool:
        self.verify_paths()
        if not self.installed:
            return False
        self.active.rename(self.retired)
        return True
