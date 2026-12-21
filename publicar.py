"""Robô do agendador: publica no Instagram os posts da fila que já passaram da hora.

Cada post fica numa pasta dentro de fila/, com um post.json e as imagens em JPEG:

    fila/2026-12-23-nome-do-post/
        post.json
        1.jpg
        2.jpg

post.json:
    {
      "publicar_em": "2026-12-23T09:00:00-03:00",
      "legenda": "Texto da legenda",
      "imagens": ["1.jpg", "2.jpg"],
      "status": "agendado"
    }

O robô só mexe em posts com status "agendado". Depois de publicar, grava
status "publicado", o id e o link do post. Se der erro, tenta de novo nas
próximas rodadas, até 3 vezes, e depois marca status "erro".

Variáveis de ambiente:
    IG_TOKEN        token de acesso do Instagram (segredo do GitHub)
    GITHUB_REPOSITORY  dono/repositório (o GitHub preenche sozinho)
    BRANCH          ramo onde estão as imagens (padrão: main)
"""

import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
FILA = RAIZ / "fila"
CONFIG = json.loads((RAIZ / "config.json").read_text(encoding="utf-8"))

API = f"https://{CONFIG['graph_host']}/{CONFIG['api_version']}"
IG_USER_ID = CONFIG["ig_user_id"]
MAX_TENTATIVAS = 3


class ErroMeta(Exception):
    pass


def chamar(metodo, caminho, token, params=None):
    params = dict(params or {})
    params["access_token"] = token
    url = f"{API}/{caminho}"
    dados = urllib.parse.urlencode(params).encode()
    if metodo == "GET":
        req = urllib.request.Request(f"{url}?{dados.decode()}")
    else:
        req = urllib.request.Request(url, data=dados, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        corpo = e.read().decode(errors="replace")
        try:
            erro = json.loads(corpo).get("error", {})
            msg = f"{erro.get('message')} (código {erro.get('code')}, subcódigo {erro.get('error_subcode')})"
        except ValueError:
            msg = corpo[:300]
        raise ErroMeta(msg) from None


def esperar_container(container_id, token, limite_s=300):
    """A Meta baixa a imagem e prepara o container; só dá para publicar quando fica FINISHED."""
    inicio = time.time()
    while True:
        st = chamar("GET", container_id, token, {"fields": "status_code,status"})
        codigo = st.get("status_code")
        if codigo == "FINISHED":
            return
        if codigo in ("ERROR", "EXPIRED"):
            raise ErroMeta(f"container {container_id} com status {codigo}: {st.get('status')}")
        if time.time() - inicio > limite_s:
            raise ErroMeta(f"container {container_id} não ficou pronto em {limite_s}s")
        time.sleep(5)


def url_publica(pasta, arquivo):
    repo = os.environ["GITHUB_REPOSITORY"]
    ramo = os.environ.get("BRANCH", "main")
    caminho = urllib.parse.quote(f"fila/{pasta.name}/{arquivo}")
    return f"https://raw.githubusercontent.com/{repo}/{ramo}/{caminho}"


def publicar(pasta, post, token):
    imagens = post["imagens"]
    legenda = post.get("legenda", "")
    if len(legenda) > 2200:
        raise ErroMeta(f"a legenda tem {len(legenda)} caracteres; o Instagram aceita no máximo 2200")
    if not 1 <= len(imagens) <= 10:
        raise ErroMeta("o post precisa ter de 1 a 10 imagens")
    for nome in imagens:
        if not nome.lower().endswith((".jpg", ".jpeg")):
            raise ErroMeta(f"{nome}: o Instagram só aceita JPEG")
        if not (pasta / nome).exists():
            raise ErroMeta(f"{nome}: arquivo não encontrado na pasta")

    if len(imagens) == 1:
        c = chamar("POST", f"{IG_USER_ID}/media", token,
                   {"image_url": url_publica(pasta, imagens[0]), "caption": legenda})
        container = c["id"]
    else:
        filhos = []
        for nome in imagens:
            c = chamar("POST", f"{IG_USER_ID}/media", token,
                       {"image_url": url_publica(pasta, nome), "is_carousel_item": "true"})
            filhos.append(c["id"])
        for f in filhos:
            esperar_container(f, token)
        c = chamar("POST", f"{IG_USER_ID}/media", token,
                   {"media_type": "CAROUSEL", "children": ",".join(filhos), "caption": legenda})
        container = c["id"]

    esperar_container(container, token)
    pub = chamar("POST", f"{IG_USER_ID}/media_publish", token, {"creation_id": container})
    media_id = pub["id"]
    try:
        info = chamar("GET", media_id, token, {"fields": "permalink"})
        link = info.get("permalink")
    except ErroMeta:
        link = None
    return media_id, link


def agora():
    return dt.datetime.now(dt.timezone.utc)


def main():
    token = os.environ.get("IG_TOKEN", "").strip()
    if not token:
        print("IG_TOKEN não configurado: nada a fazer.")
        return 0

    if os.environ.get("VERIFICAR") == "1":
        eu = chamar("GET", IG_USER_ID, token, {"fields": "username"})
        print(f"Token OK: conta @{eu.get('username')} (id {IG_USER_ID})")
        lim = chamar("GET", f"{IG_USER_ID}/content_publishing_limit", token, {"fields": "quota_usage,config"})
        print(f"Limite de publicação: {lim}")

    pastas = sorted(p for p in FILA.iterdir() if (p / "post.json").exists()) if FILA.exists() else []
    falhas = 0
    for pasta in pastas:
        arq = pasta / "post.json"
        post = json.loads(arq.read_text(encoding="utf-8"))
        if post.get("status") != "agendado":
            continue
        quando = dt.datetime.fromisoformat(post["publicar_em"])
        if quando.tzinfo is None:
            raise SystemExit(f"{pasta.name}: publicar_em precisa ter fuso, ex. -03:00")
        if quando > agora():
            continue

        print(f"Publicando {pasta.name} (marcado para {post['publicar_em']})")
        try:
            media_id, link = publicar(pasta, post, token)
            post.update(status="publicado", publicado_em=agora().isoformat(timespec="seconds"),
                        media_id=media_id, link=link)
            post.pop("ultimo_erro", None)
            print(f"  publicado: {link or media_id}")
        except (ErroMeta, KeyError) as e:
            falhas += 1
            post["tentativas"] = post.get("tentativas", 0) + 1
            post["ultimo_erro"] = str(e)
            if post["tentativas"] >= MAX_TENTATIVAS:
                post["status"] = "erro"
            print(f"  ERRO (tentativa {post['tentativas']}): {e}")
        arq.write_text(json.dumps(post, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())
