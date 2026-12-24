# Fila de posts

Cada post é uma pasta aqui dentro, com o `post.json` e as imagens em JPG.
O robô confere a fila a cada 15 minutos e publica o que já passou da hora.

Status possíveis no `post.json`:

- `agendado`: esperando a hora.
- `publicado`: já saiu, com o link do post.
- `erro`: falhou 3 vezes; o motivo fica em `ultimo_erro`.
- `pausado`: o robô ignora. Use para segurar um post sem apagar.

## Reels
No post.json, use "video": "reel.mp4" (no lugar de "imagens") e, se quiser, "capa": "capa.jpg" e "mostrar_no_feed": true. Vídeo MP4 H.264 + AAC, 9:16.
Para testar sem publicar: Actions > Publicar posts agendados > Run workflow, campo "testar" = nome da pasta.
