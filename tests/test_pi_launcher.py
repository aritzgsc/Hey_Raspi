"""Comprobaciones estáticas del camino de arranque Linux/Raspberry Pi."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_linux_launchers_have_valid_posix_shell_syntax():
    shell = shutil.which("sh")
    if shell is None:
        pytest.skip("No hay un intérprete POSIX disponible en este equipo.")
    for name in ("arrancar.sh", "arrancar_vivienda.sh", "preparar_pi.sh", "deploy/install_pi.sh"):
        result = subprocess.run(
            [shell, "-n", str(ROOT / name)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, f"{name}: {result.stderr}"


def test_pi_preparation_uses_the_arm64_dependency_profile():
    script = (ROOT / "preparar_pi.sh").read_text(encoding="utf-8")
    assert ".venv/bin/python -m pip install -r requirements-pi.txt" in script
    assert "sudo pip" not in script
    assert "requirements.lock" not in script


def test_linux_launcher_defaults_to_simulation_without_overriding_explicit_transport():
    script = (ROOT / "arrancar.sh").read_text(encoding="utf-8")
    assert "scripts/manage.py run" in script
    assert "HEYRASPI_TRANSPORT=memory" in script
    assert "unset HEYRASPI_TRANSPORT" in script
    assert "grep -Eq" in script
    assert 'exec "$PYTHON" scripts/manage.py run "$@"' in script


def test_two_house_launchers_use_isolated_data_and_shared_exclusive_hardware():
    script = (ROOT / "arrancar_vivienda.sh").read_text(encoding="utf-8")
    assert ".local/houses/fisica" in script
    assert ".local/houses/personal" in script
    assert "PORT=8765" in script
    assert "PORT=8766" in script
    assert "export HEYRASPI_TRANSPORT=memory" in script
    # El pinout fijo solo se selecciona al arrancar la vivienda física con --hardware.
    hardware = script.split('if [ "${1:-}" = "--hardware" ]; then', 1)[1].split("fi", 1)[0]
    assert "HEYRASPI_TRANSPORT=mqtt-physical" in hardware
    assert "HEYRASPI_GPIO_MUTE=1" in hardware
    assert "HEYRASPI_GPIO_BUTTON_PIN=27" in hardware
    assert "HEYRASPI_GPIO_LED_PIN=17" in hardware
    assert "GPIOZERO_PIN_FACTORY=lgpio" in hardware
    assert "HEYRASPI_GPIO_BUTTON_PIN=" not in script.replace(hardware, "")
    assert "HEYRASPI_GPIO_LED_PIN=" not in script.replace(hardware, "")
    assert 'exec 9>"$ROOT/.local/houses/.active.lock"' in script
    assert "flock -n 9" in script
    assert "export HEYRASPI_LAN_HTTPS=1" in script


def test_two_house_launcher_preserves_gpio_and_excludes_second_house(tmp_path):
    shell = shutil.which("sh")
    if os.name == "nt" or shell is None or shutil.which("flock") is None:
        pytest.skip("La exclusión de viviendas requiere Linux y flock.")
    import fcntl

    launcher = tmp_path / "arrancar_vivienda.sh"
    shutil.copyfile(ROOT / launcher.name, launcher)
    stub = tmp_path / "arrancar.sh"
    stub.write_text(
        "#!/bin/sh\n"
        'printf "%s|%s|%s|%s|%s|%s\\n" "$HEYRASPI_DATA_DIR" '
        '"$HEYRASPI_TRANSPORT" "$HEYRASPI_GPIO_BUTTON_PIN" '
        '"$HEYRASPI_GPIO_LED_PIN" "$1" "$2"\n',
        encoding="utf-8",
    )
    stub.chmod(0o700)
    env = {
        **os.environ,
        "HEYRASPI_TRANSPORT": "mqtt",
        "HEYRASPI_GPIO_BUTTON_PIN": "17",
        "HEYRASPI_GPIO_LED_PIN": "27",
    }
    for house, port, transport in (
        ("fisica", 8765, "mqtt"),
        ("personal", 8766, "memory"),
    ):
        result = subprocess.run(
            [shell, str(launcher), house],
            env=env,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == (
            f"{tmp_path}/.local/houses/{house}|{transport}|17|27|--port|{port}"
        )

    result = subprocess.run(
        [shell, str(launcher), "fisica", "--hardware"],
        env=env,
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == (
        f"{tmp_path}/.local/houses/fisica|mqtt-physical|27|17|--port|8765"
    )

    lock = tmp_path / ".local/houses/.active.lock"
    with lock.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for house in ("fisica", "personal"):
            result = subprocess.run(
                [shell, str(launcher), house],
                env=env,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            assert result.returncode == 75
            assert "Ya hay una vivienda en ejecución" in result.stderr
            assert result.stdout == ""

    result = subprocess.run(
        [shell, str(launcher), "personal"],
        env=env,
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_pi_installer_plan_is_non_destructive_and_runs_without_pi_hardware():
    shell = shutil.which("sh")
    if shell is None:
        pytest.skip("No hay un intérprete POSIX disponible en este equipo.")
    result = subprocess.run(
        [shell, str(ROOT / "deploy/install_pi.sh"), "--plan"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert "SIN PROBAR EN HARDWARE" in result.stdout
    assert "Plan:" in result.stdout


def test_two_house_launcher_rejects_unknown_house_without_starting_server():
    shell = shutil.which("sh")
    if shell is None:
        pytest.skip("No hay un intérprete POSIX disponible en este equipo.")
    result = subprocess.run(
        [shell, str(ROOT / "arrancar_vivienda.sh"), "desconocida"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    assert "Vivienda no válida" in result.stderr


def test_linux_entrypoints_are_executable():
    if os.name == "nt":
        pytest.skip("Los permisos ejecutables POSIX se comprueban en Linux.")
    for name in ("arrancar.sh", "arrancar_vivienda.sh", "preparar_pi.sh"):
        assert (ROOT / name).stat().st_mode & 0o111, f"{name} debe tener permiso ejecutable"
