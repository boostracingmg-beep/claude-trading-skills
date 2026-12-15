"""Per-install settings made from the dashboard, so clients never edit files.

* ``state/settings.json``: terms acceptance, broker choice, total capital.
* ``state/secrets.env``: the client's own broker keys (local file, never sent
  anywhere except to the broker itself). Environment variables already set
  win over this file.

``apply()`` layers these on top of config.yaml after it loads. Real-money
trading still needs the explicit confirmation typed in the settings page,
which is what sets the live acknowledgement for config.assert_live_allowed.
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

from autotrader.config import LIVE_ACK_ENV, LIVE_ACK_VALUE, AppConfig

TERMS_VERSION = 1
LIVE_PHRASE = "OPERAR COM DINHEIRO REAL"
BROKERS = {
    "sim": "Simulação no próprio app (sem corretora)",
    "alpaca_paper": "Alpaca, conta de teste (paper)",
    "alpaca_live": "Alpaca, conta real (dinheiro real)",
}
SECRET_KEYS = ("ALPACA_API_KEY", "ALPACA_SECRET_KEY")

TERMS_HTML = """
<h3>1. O que é o Autotrader</h3>
<p>Um programa que roda no seu computador e executa regras automáticas de compra e venda
na <b>sua própria conta</b>, na corretora que você escolher. O vendedor não recebe, não guarda
e não movimenta o seu dinheiro, e não tem acesso às suas chaves.</p>
<h3>2. Não é recomendação de investimento</h3>
<p>As regras do programa são gerais e não levam em conta o seu perfil, objetivos ou situação
financeira. Nada no programa é recomendação individual, consultoria ou promessa de lucro.</p>
<h3>3. Riscos</h3>
<p>Investir em ações, cripto e outros ativos pode causar <b>perda de parte ou de todo o
capital</b>. Resultados de testes no passado (backtests) não garantem resultados futuros.
Falhas de internet, da corretora, de dados ou do próprio programa podem gerar ordens
erradas, atrasadas ou não executadas.</p>
<h3>4. Suas responsabilidades</h3>
<p>Você decide ligar o modo real, o valor do capital e os limites de risco, e acompanha a
sua conta. Comece pela simulação. Use o botão “Parar tudo agora” sempre que tiver dúvida.</p>
<h3>5. Licença</h3>
<p>A licença é pessoal, mensal e intransferível. Sem licença válida o programa continua
protegendo as posições abertas (stop e alvo), mas não abre novas operações.</p>
"""


def _state(base: Path, cfg: AppConfig) -> Path:
    return base / cfg.state_dir


def load(base: Path, cfg: AppConfig) -> dict:
    p = _state(base, cfg) / "settings.json"
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except (OSError, ValueError):
        return {}


def save(base: Path, cfg: AppConfig, data: dict) -> None:
    p = _state(base, cfg) / "settings.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def terms_accepted(base: Path, cfg: AppConfig) -> bool:
    return load(base, cfg).get("terms_version") == TERMS_VERSION


def accept_terms(base: Path, cfg: AppConfig) -> None:
    data = load(base, cfg)
    data["terms_version"] = TERMS_VERSION
    data["terms_accepted_at"] = datetime.now().isoformat(timespec="seconds")
    save(base, cfg, data)


# ----------------------------------------------------------------- secrets
def secrets_path(base: Path, cfg: AppConfig) -> Path:
    return _state(base, cfg) / "secrets.env"


def read_secrets(base: Path, cfg: AppConfig) -> dict[str, str]:
    p = secrets_path(base, cfg)
    out: dict[str, str] = {}
    if p.is_file():
        for line in p.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


def write_secrets(base: Path, cfg: AppConfig, values: dict[str, str]) -> None:
    cur = read_secrets(base, cfg)
    cur.update({k: v for k, v in values.items() if v})
    p = secrets_path(base, cfg)
    p.parent.mkdir(parents=True, exist_ok=True)
    body = "# Chaves da SUA corretora. Não envie este arquivo para ninguém.\n"
    body += "".join(f"{k}={v}\n" for k, v in cur.items())
    p.write_text(body, encoding="utf-8")
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass


def has_keys(base: Path, cfg: AppConfig) -> bool:
    s = read_secrets(base, cfg)
    return all(os.environ.get(k) or s.get(k) for k in SECRET_KEYS)


def mask(v: str | None) -> str:
    return "" if not v else ("•" * 6 + v[-4:])


# ------------------------------------------------------------------- apply
def apply(cfg: AppConfig, base: Path) -> list[str]:
    """Layer the dashboard settings on cfg (in place). Returns notes for the UI."""
    notes: list[str] = []
    data = load(base, cfg)
    for k, v in read_secrets(base, cfg).items():
        os.environ.setdefault(k, v)
    choice = data.get("broker")
    if choice in ("alpaca_paper", "alpaca_live"):
        if not has_keys(base, cfg):
            notes.append("Chaves da Alpaca não encontradas: usando a simulação do app.")
            choice = "sim"
    if choice == "sim":
        cfg.broker.name, cfg.broker.crypto, cfg.broker.mode = "paper", "same", "paper"
        cfg.broker.live_enabled = False
    elif choice == "alpaca_paper":
        cfg.broker.name, cfg.broker.crypto, cfg.broker.mode = "alpaca", "same", "paper"
        cfg.broker.live_enabled = False
    elif choice == "alpaca_live":
        if data.get("live_confirmed") == LIVE_PHRASE:
            cfg.broker.name, cfg.broker.crypto, cfg.broker.mode = "alpaca", "same", "live"
            cfg.broker.live_enabled = True
            os.environ[LIVE_ACK_ENV] = LIVE_ACK_VALUE
        else:
            cfg.broker.name, cfg.broker.mode = "alpaca", "paper"
            notes.append("Modo real não confirmado: usando a conta de teste.")
    cap = data.get("total_capital")
    if isinstance(cap, (int, float)) and cap > 0:
        cfg.allocation.total_capital = float(cap)
        cfg.validate()  # re-split the capital across the three strategies
    return notes
