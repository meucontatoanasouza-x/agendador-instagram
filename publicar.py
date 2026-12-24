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

Reels (vídeo) usam "video" no lugar de "imagens":
    {
      "publicar_em": "2026-12-24T19:00:00-03:00",
      "legenda": "Texto da legenda",
      "video": "reel.mp4",
      "capa": "capa.jpg",          (opcional, JPEG)
      "mostrar_no_feed": true,     (opcional, padrão true)
      "status": "agendado"
    }
    Vídeo: MP4, H.264 + AAC, 9:16, de 3 s a 15 min, até 300 MB.

Para testar um post sem publicar, rode o workflow à mão com o campo
"testar" = nome da pasta: o robô cria o container na Meta, espera ficar
pronto e para aí (nada sai no Instagram).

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


def criar_container_reel(pasta, post, token):
    video = post["video"]
    if not video.lower().endswith(".mp4"):
        raise ErroMeta(f"{video}: o reel precisa ser MP4")
    if not (pasta / video).exists():
        raise ErroMeta(f"{video}: arquivo não encontrado na pasta")
    params = {"media_type": "REELS", "video_url": url_publica(pasta, video),
              "caption": post.get("legenda", ""),
              "share_to_feed": "true" if post.get("mostrar_no_feed", True) else "false"}
    capa = post.get("capa")
    if capa:
        if not capa.lower().endswith((".jpg", ".jpeg")) or not (pasta / capa).exists():
            raise ErroMeta(f"{capa}: a capa precisa ser um JPEG que esteja na pasta")
        params["cover_url"] = url_publica(pasta, capa)
    c = chamar("POST", f"{IG_USER_ID}/media", token, params)
    # vídeo demora mais: a Meta baixa e processa antes de liberar
    esperar_container(c["id"], token, limite_s=600)
    return c["id"]


def criar_container(pasta, post, token):
    legenda = post.get("legenda", "")
    if len(legenda) > 2200:
        raise ErroMeta(f"a legenda tem {len(legenda)} caracteres; o Instagram aceita no máximo 2200")
    if post.get("video"):
        return criar_container_reel(pasta, post, token)
    imagens = post["imagens"]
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
    return container


def publicar(pasta, post, token):
    container = criar_container(pasta, post, token)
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

    testar = os.environ.get("TESTAR", "").strip()
    if testar:
        pasta = FILA / testar
        post = json.loads((pasta / "post.json").read_text(encoding="utf-8"))
        print(f"Teste sem publicar: {testar}")
        c = criar_container(pasta, post, token)
        print(f"  TESTE OK: container {c} ficou FINISHED (não publicado; a Meta descarta em 24 h)")
        return 0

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
