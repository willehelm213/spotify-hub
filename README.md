# Spotify Hub — Painel de Análise de Playlists

Painel web local em **Python 3** (sem dependências externas) para ler playlists do Spotify e gerar infográficos interativos sobre gostos musicais, artistas, décadas, popularidade e estrutura das faixas.

---

## ✨ Recursos

- **Zero dependências externas:** usa apenas a biblioteca padrão do Python 3 (`http.server`, `urllib`, `hashlib`, `json`, `webbrowser`).
- **Autenticação segura (OAuth 2.0 PKCE):** login direto na sua conta Spotify sem precisar expor *Client Secret*, com renovação automática de token (`~/.painel_playlist.json`).
- **KPIs e curiosidades:** visão geral da playlist com métricas agregadas.
- **Infográficos e gráficos:** distribuição por artistas, décadas, popularidade, álbuns, tipos, durações e gêneros.
- **Detecção de faixas repetidas** e **detalhes de álbum** com cache local.
- **Resiliência de API:** tratamento automático de limite de taxa (`HTTP 429` com `Retry-After`) e suporte a playlists com até 3.000 faixas.

---

## 📋 Requisitos

1. **Python 3.8+** instalado no computador.
2. Um aplicativo criado no [Spotify for Developers](https://developer.spotify.com/dashboard) com:
   - **Redirect URI** configurado para:
     ```
     http://127.0.0.1:8888/callback
     ```
   - Copie o **Client ID** gerado.

---

## 🚀 Como usar

1. Clone o repositório:
   ```bash
   git clone https://github.com/willehelm213/spotify-hub.git
   cd spotify-hub
   ```

2. Execute o servidor local:
   ```bash
   python3 painel_playlist.py
   ```
   *(No Windows, use `python painel_playlist.py`)*

3. O navegador abrirá automaticamente em **`http://127.0.0.1:8888`**.
4. Informe seu **Client ID**, faça login com sua conta do Spotify e cole o link (ou ID) da playlist para gerar o painel.

---

## 📄 Licença

Distribuído sob a licença **MIT**. Veja o arquivo [LICENSE](LICENSE) para mais detalhes.
