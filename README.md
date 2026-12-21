# Agendador de posts da Ana

Publica no Instagram, na hora marcada, as artes aprovadas e exportadas do Canva,
pela API oficial da Meta. Roda no GitHub Actions, sem computador ligado.

- `fila/`: um post por pasta (`post.json` + imagens JPG). Veja `fila/LEIA-ME.md`.
- `publicar.py`: o robô.
- `.github/workflows/publicar.yml`: roda o robô a cada 15 minutos.
- `config.json`: id da conta do Instagram e versão da API. O token não fica aqui:
  ele é o segredo `IG_TOKEN` do repositório.

As imagens precisam estar num endereço público para a Meta baixar, por isso este
repositório é público. O token nunca aparece nele.
