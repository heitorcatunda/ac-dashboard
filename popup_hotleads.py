"""Bloco do popup do site no Slack: a conversão por kit que o Hotleads fecha todo dia às 06:00.

Lê GET https://hotleads.hashtagtreinamentos.com/api/popup/diario com um token de serviço só de
leitura (secret HOTLEADS_POPUP_TOKEN, escopo `popup`). O que volta é agregado por dia, kit e
`src`, sem dado de pessoa.

O bloco vai SÓ na mensagem do Slack: a página do GitHub Pages é pública e não recebe nada daqui.

Falha não derruba o report: sem o token, ou com o Hotleads fora, o bloco diz que não mediu e por
quê, em vez de sumir (sumir pareceria "popup sem movimento").

Régua (a mesma da tela /popup do Hotleads):
  * envios: envio do form do popup no backup de submits (kit em modo form);
  * cliques: clique no botão do popup (kit em modo botão), pelo GA4;
  * exibições: popup que apareceu na tela, pelo GA4;
  * taxa: envios (form) ou cliques (botão) sobre exibições;
  * `null` na API = não medido, nunca zero. O GA4 de ontem é provisório: consolida em até ~48 h,
    e a rotina refaz os dois dias seguintes.
"""
import os
from datetime import date, datetime, timedelta, timezone

import requests

BRT = timezone(timedelta(hours=-3))
URL_PADRAO = "https://hotleads.hashtagtreinamentos.com"
MAX_LINHAS = 8


def ontem_brt(agora: datetime = None) -> date:
    agora = agora or datetime.now(BRT)
    return agora.astimezone(BRT).date() - timedelta(days=1)


def buscar(ontem: date):
    """Os últimos 7 dias até ontem. Devolve (payload, None) ou (None, motivo)."""
    token = os.getenv("HOTLEADS_POPUP_TOKEN", "").strip()
    if not token:
        return None, "sem o secret HOTLEADS_POPUP_TOKEN"
    url = os.getenv("HOTLEADS_URL", URL_PADRAO).rstrip("/") + "/api/popup/diario"
    params = {"desde": (ontem - timedelta(days=6)).isoformat(), "ate": ontem.isoformat()}
    try:
        r = requests.get(url, params=params, timeout=30,
                         headers={"X-Hotleads-Token": token, "User-Agent": "ac-dashboard/1.0"})
    except requests.RequestException as e:
        return None, f"o Hotleads não respondeu ({type(e).__name__})"
    if r.status_code == 401:
        return None, "o Hotleads recusou o token (401): vencido ou revogado?"
    if r.status_code != 200:
        return None, f"o Hotleads respondeu {r.status_code}"
    try:
        return r.json(), None
    except ValueError:
        return None, "a resposta do Hotleads não veio em JSON"


def _qtd(v, rotulo: str) -> str:
    """`1,500 exibições`, ou `exibições: não medido` quando a API mandou null."""
    return f"{rotulo}: não medido" if v is None else f"{v:,} {rotulo}"


def _taxa(conv, exib) -> str:
    if conv is None or exib is None or not exib:
        return "—"
    return f"{round(100.0 * conv / exib, 1)}%"


def _soma(valores):
    """Soma dos trechos; um trecho não medido deixa o total não medido (nunca um parcial)."""
    valores = list(valores)
    if not valores or any(v is None for v in valores):
        return None
    return sum(valores)


def _modo(modo) -> str:
    return "botão" if modo == "button" else (modo or "?")


def montar(payload: dict, ontem: date) -> list:
    """Os blocos do Slack a partir do payload do /api/popup/diario. Função pura."""
    dia = ontem.isoformat()
    trechos = [t for t in payload.get("trechos", []) if t.get("dia") == dia]
    titulo = f":mailbox_with_mail: *Popup do site · ontem ({ontem:%d/%m})*"

    if not trechos:
        texto = titulo + "\nNenhum popup fechado para ontem (a rotina das 06:00 ainda não fechou o dia, ou não havia kit no ar)."
        return [{"type": "divider"}, {"type": "section", "text": {"type": "mrkdwn", "text": texto}}]

    # O dia por kit: os trechos do mesmo kit (troca de arte no meio do dia) somam.
    kits = {}
    for t in trechos:
        kits.setdefault((t.get("kit"), t.get("modo")), []).append(t)
    linhas = []
    for (kit, modo), ts in list(kits.items())[:MAX_LINHAS]:
        exib = _soma(t.get("exibicoes") for t in ts)
        if modo == "form":
            conv, nome = _soma(t.get("envios") for t in ts), "envios"
        else:
            conv, nome = _soma(t.get("cliques") for t in ts), "cliques"
        linhas.append(f"• *{kit}* ({_modo(modo)}): {_qtd(exib, 'exibições')} · {_qtd(conv, nome)} · taxa {_taxa(conv, exib)}")
    if len(kits) > MAX_LINHAS:
        linhas.append(f"_...e mais {len(kits) - MAX_LINHAS} kits na tela /popup do Hotleads_")

    # Os últimos 7 dias por kit, como a API os resume (taxa só com o período inteiro medido).
    semana = []
    for k in payload.get("por_kit", [])[:MAX_LINHAS]:
        if k.get("modo") == "form":
            por_dia = k.get("envios_por_dia")
            ritmo = "envios/dia não medido" if por_dia is None else f"{por_dia:,} envios/dia"
        else:
            ritmo = _qtd(k.get("cliques"), "cliques")
        taxa = k.get("taxa")
        semana.append(f"• *{k.get('kit')}*: {ritmo} · taxa {'—' if taxa is None else str(taxa) + '%'} · {k.get('dias_no_ar', 0)} dias no ar")

    # Página de destino do link do popup: inscrição e venda nova pelo src, ontem.
    srcs = [s for s in payload.get("por_src", []) if s.get("dia") == dia]
    destino = [f"• `{s.get('src')}`: {_qtd(s.get('envios_destino'), 'inscrições')} no destino · {_qtd(s.get('vendas'), 'vendas')}"
               for s in srcs[:MAX_LINHAS]]

    avisos = []
    fechado_ate = (payload.get("medido_ate") or {}).get("envios")
    if not fechado_ate or fechado_ate < dia:
        avisos.append("envios de ontem ainda não fechados pela rotina")
    if any(t.get("exibicoes") is None for t in trechos):
        avisos.append("exibição e clique sem o GA4 em parte do dia: taxa não medida")
    elif trechos:
        avisos.append("GA4 de ontem é provisório (consolida em até ~48 h)")

    texto = titulo + "\n" + "\n".join(linhas)
    if semana:
        texto += "\n\n*Últimos 7 dias*\n" + "\n".join(semana)
    if destino:
        texto += "\n\n*Destino do link (ontem)*\n" + "\n".join(destino)
    blocos = [{"type": "divider"}, {"type": "section", "text": {"type": "mrkdwn", "text": texto[:2900]}}]
    if avisos:
        blocos.append({"type": "context", "elements": [{"type": "mrkdwn", "text": "_" + " · ".join(avisos) + "_"}]})
    return blocos


def blocos_slack(agora: datetime = None) -> list:
    """Os blocos prontos para o send_slack. Nunca levanta: erro vira um bloco que diz o motivo."""
    ontem = ontem_brt(agora)
    try:
        payload, motivo = buscar(ontem)
        if payload is not None:
            return montar(payload, ontem)
    except Exception as e:  # o report do AC não pode cair por causa do bloco do popup
        motivo = f"erro ao montar o bloco ({type(e).__name__})"
    print(f"  Popup (Hotleads): não medido: {motivo}")
    texto = f":mailbox_with_mail: *Popup do site · ontem ({ontem:%d/%m})*\n:warning: Não medido: {motivo}"
    return [{"type": "divider"}, {"type": "section", "text": {"type": "mrkdwn", "text": texto}}]
