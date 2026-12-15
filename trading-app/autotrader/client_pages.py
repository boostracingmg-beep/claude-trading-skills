"""Client pages: terms on first use, licence activation and the settings form."""

from __future__ import annotations

import html

from autotrader.report import _page
from autotrader.settings import BROKERS, LIVE_PHRASE, TERMS_HTML

FORM_CSS = (
    "<style>.f label{display:block;font-weight:600;margin:14px 0 6px}"
    ".f input[type=text],.f input[type=password],.f input[type=number],.f textarea,.f select{"
    "width:100%;padding:12px 14px;border-radius:12px;border:1px solid var(--line);"
    "background:var(--card2);color:var(--text);font:inherit}.f textarea{min-height:90px}"
    ".f .opt{display:flex;gap:10px;align-items:flex-start;padding:12px;border:1px solid var(--line);"
    "border-radius:12px;margin:8px 0;background:var(--card2);cursor:pointer}"
    ".f .opt input{margin-top:4px}.f .row2{display:grid;gap:12px}"
    "@media(min-width:760px){.f .row2{grid-template-columns:1fr 1fr}}"
    ".f button.action{margin-top:18px}.danger{border-color:rgba(255,93,93,.45)!important}</style>"
)


def _msg(text: str, ok: bool | None) -> str:
    if not text:
        return ""
    cls = "up" if ok else ("down" if ok is False else "")
    return f"<div class='toast {cls}'>{html.escape(text)}</div>"


def terms_page(token: str) -> str:
    body = (
        "<section class='card'><h2>Antes de começar</h2><p class='lead'>Leia e aceite os termos "
        "de uso. Você só precisa fazer isso uma vez neste computador.</p>"
        f"<div class='in'>{TERMS_HTML}</div>"
        "<form method='post' action='/termos' class='f'>"
        f"<input type='hidden' name='token' value='{token}'>"
        "<label class='opt'><input type='checkbox' name='ok' value='1' required>"
        "<span>Li e aceito os termos. Entendo que posso perder dinheiro e que o programa "
        "não é recomendação de investimento.</span></label>"
        "<button class='action'>Aceitar e continuar</button></form></section>"
    )
    return _page("Termos de uso", "Autotrader", FORM_CSS + body, nav=False)


def license_page(status, token: str, msg: str = "", ok: bool | None = None) -> str:
    if not status.enabled:
        info = "<p>Esta cópia não exige licença.</p>"
    elif status.ok:
        info = (
            f"<p><span class='pill ok'>ATIVA</span> {html.escape(status.client)} · vale até "
            f"<b>{html.escape(status.expires)}</b> ({status.days_left} dia(s))</p>"
        )
    else:
        info = (
            f"<p><span class='pill bad'>SEM LICENÇA</span> {html.escape(status.reason)}. "
            "Suas posições abertas continuam protegidas (stop e alvo), mas o app não abre "
            "novas operações.</p>"
        )
    body = (
        f"{_msg(msg, ok)}<section class='card'><h2>🔑 Licença</h2>{info}"
        "<form method='post' action='/licenca' class='f'>"
        f"<input type='hidden' name='token' value='{token}'>"
        "<label>Cole aqui a chave de licença que você recebeu</label>"
        "<textarea name='license' placeholder='AT1.…' required></textarea>"
        "<button class='action'>Ativar licença</button></form>"
        "<p class='sub'>A licença é verificada no seu computador, sem enviar dados para "
        "ninguém. Para renovar, fale com quem vendeu o app.</p></section>"
    )
    return _page("Licença", "Ativar ou renovar", FORM_CSS + body)


def settings_page(
    current: dict, key_hint: str, token: str, msg: str = "", ok: bool | None = None
) -> str:
    choice = current.get("broker", "sim")
    opts = ""
    for k, label in BROKERS.items():
        chk = " checked" if k == choice else ""
        extra = " danger" if k == "alpaca_live" else ""
        opts += (
            f"<label class='opt{extra}'><input type='radio' name='broker' value='{k}'{chk}>"
            f"<span>{html.escape(label)}</span></label>"
        )
    cap = current.get("total_capital") or ""
    body = (
        f"{_msg(msg, ok)}<form method='post' action='/ajustes' class='f'>"
        f"<input type='hidden' name='token' value='{token}'>"
        "<section class='card'><h2>1. Onde o app vai operar</h2>"
        "<p class='sub'>Comece pela simulação ou pela conta de teste. O modo real só liga com a "
        "confirmação no passo 3.</p>"
        f"{opts}</section>"
        "<section class='card'><h2>2. Chaves da sua corretora (Alpaca)</h2>"
        "<p class='sub'>No site da Alpaca, entre na sua conta e gere as chaves de API "
        "(“API Keys”). Use as chaves da conta de teste (paper) para a conta de teste e as "
        "da conta real para o modo real. Elas ficam salvas só neste computador.</p>"
        "<div class='row2'><div><label>Key ID</label>"
        f"<input type='text' name='key' autocomplete='off' placeholder='{html.escape(key_hint) or 'PK…'}'>"
        "</div><div><label>Secret Key</label>"
        "<input type='password' name='secret' autocomplete='off' "
        "placeholder='deixe em branco para manter a atual'></div></div></section>"
        "<section class='card'><h2>3. Capital e confirmação</h2>"
        "<label>Capital total dividido entre as 3 estratégias (US$)</label>"
        f"<input type='number' name='capital' min='100' step='100' value='{html.escape(str(cap))}'"
        " placeholder='ex.: 30000'>"
        "<label>Para operar com dinheiro real, digite exatamente: "
        f"<code>{LIVE_PHRASE}</code></label>"
        "<input type='text' name='live_phrase' autocomplete='off' placeholder='só no modo real'>"
        "<p class='sub'>Hoje só o app principal opera na corretora. A Carteira Momentum e o "
        "Rompimento BTC continuam simulados dentro do app.</p>"
        "<button class='action'>Salvar e testar a conexão</button></section></form>"
    )
    return _page("Ajustes", "Corretora, chaves e capital", FORM_CSS + body)
