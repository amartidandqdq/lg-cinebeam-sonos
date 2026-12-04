"""scripts/ci_venv.sh : les environnements Python de la CI locale (dans CI_ENV) sont gardés d'un
push à l'autre, et refaits à neuf quand requirements*.txt change. `uv` est remplacé par un faux
qui note ses appels : aucun réseau, aucun vrai Python installé."""

import pathlib
import subprocess

ROOT = pathlib.Path(__file__).resolve().parent.parent
LIB = ROOT / "scripts" / "ci_venv.sh"

FAUX_UV = """#!/usr/bin/env bash
# Faux uv : « venv -q --python V DIR » crée DIR/bin/python ; « pip install ... » note l'appel.
if [ "$1" = venv ]; then
  dir=${@: -1}; mkdir -p "$dir/bin"; printf '#!/bin/sh\\n' > "$dir/bin/python"; chmod +x "$dir/bin/python"
  echo "venv $*" >> "$UV_LOG"
elif [ "$1" = pip ]; then
  echo "pip $*" >> "$UV_LOG"
fi
"""


def preparer(tmp_path, venv):
    env = {"PATH": f"{tmp_path / 'bin'}:/usr/bin:/bin", "UV_LOG": str(tmp_path / "uv.log")}
    subprocess.run(
        ["bash", "-c", f'. "{LIB}" && preparer_venv 3.13 "$1" req.txt req-dev.txt', "_", str(venv)],
        cwd=tmp_path, env=env, check=True,
    )
    log = tmp_path / "uv.log"
    return log.read_text().splitlines() if log.exists() else []


def test_venv_garde_puis_refait_quand_les_dependances_changent(tmp_path):
    (tmp_path / "bin").mkdir()
    uv = tmp_path / "bin" / "uv"
    uv.write_text(FAUX_UV)
    uv.chmod(0o755)
    (tmp_path / "req.txt").write_text("websockets==1.0\n")
    (tmp_path / "req-dev.txt").write_text("pytest==1.0\n")
    venv = tmp_path / "env" / "py3.13"

    appels = preparer(tmp_path, venv)
    assert [a.split()[0] for a in appels] == ["venv", "pip"]
    (venv / "temoin").write_text("")

    # Mêmes dépendances : on garde l'environnement tel quel, sans réinstaller.
    assert preparer(tmp_path, venv) == appels
    assert (venv / "temoin").exists()

    # Une dépendance change (ou disparaît) : environnement refait à neuf, rien d'ancien ne reste.
    (tmp_path / "req-dev.txt").write_text("pytest==2.0\n")
    appels2 = preparer(tmp_path, venv)
    assert [a.split()[0] for a in appels2[len(appels):]] == ["venv", "pip"]
    assert not (venv / "temoin").exists()


def test_installation_ratee_refaite_au_prochain_lancement(tmp_path):
    (tmp_path / "bin").mkdir()
    uv = tmp_path / "bin" / "uv"
    uv.write_text(FAUX_UV.replace('echo "pip $*" >> "$UV_LOG"', 'echo "pip $*" >> "$UV_LOG"; exit 1'))
    uv.chmod(0o755)
    (tmp_path / "req.txt").write_text("websockets==1.0\n")
    (tmp_path / "req-dev.txt").write_text("pytest==1.0\n")
    venv = tmp_path / "env" / "py3.13"
    env = {"PATH": f"{tmp_path / 'bin'}:/usr/bin:/bin", "UV_LOG": str(tmp_path / "uv.log")}
    cmd = ["bash", "-c", f'. "{LIB}" && preparer_venv 3.13 "$1" req.txt req-dev.txt', "_", str(venv)]
    assert subprocess.run(cmd, cwd=tmp_path, env=env).returncode != 0
    assert subprocess.run(cmd, cwd=tmp_path, env=env).returncode != 0
    # Pas d'empreinte enregistrée après un échec : la seconde fois réessaie l'installation.
    assert sum(1 for a in (tmp_path / "uv.log").read_text().splitlines() if a.startswith("pip")) == 2


def test_bac_a_sable_hors_ligne_et_ancien_venv_garde_si_echec(tmp_path):
    """Sous `ci-local run --sandbox` (pas de réseau), uv lit seulement son cache (--offline). Si la
    reconstruction échoue, l'ancien environnement reste en place pour le prochain lancement."""
    (tmp_path / "bin").mkdir()
    uv = tmp_path / "bin" / "uv"
    uv.write_text(FAUX_UV)
    uv.chmod(0o755)
    (tmp_path / "req.txt").write_text("websockets==1.0\n")
    (tmp_path / "req-dev.txt").write_text("pytest==1.0\n")
    venv = tmp_path / "env" / "py3.13"
    preparer(tmp_path, venv)
    (venv / "temoin").write_text("")

    uv.write_text(FAUX_UV.replace('echo "pip $*" >> "$UV_LOG"', 'echo "pip $*" >> "$UV_LOG"; exit 1'))
    (tmp_path / "req-dev.txt").write_text("pytest==2.0\n")
    env = {"PATH": f"{tmp_path / 'bin'}:/usr/bin:/bin", "UV_LOG": str(tmp_path / "uv.log"), "CI_SANDBOXED": "1"}
    cmd = ["bash", "-c", f'. "{LIB}" && preparer_venv 3.13 "$1" req.txt req-dev.txt', "_", str(venv)]
    assert subprocess.run(cmd, cwd=tmp_path, env=env).returncode != 0
    assert (venv / "temoin").exists()
    assert sorted(p.name for p in venv.parent.iterdir()) == ["py3.13"]
    derniers = (tmp_path / "uv.log").read_text().splitlines()[-2:]
    assert all("--offline" in a for a in derniers)
