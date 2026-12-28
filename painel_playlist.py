#!/usr/bin/env python3
"""Painel de playlist do Spotify (roda no seu computador, sem instalar nada).

Uso:  python3 painel_playlist.py
Abre o navegador em http://127.0.0.1:8888 — cole o link da playlist e pronto.

Recursos: KPIs, curiosidades, gráficos (artistas, décadas, popularidade, álbuns, tipos,
durações, gêneros), faixas repetidas e detalhes de álbum.
"""
import base64, hashlib, json, os, re, secrets, threading, time, webbrowser
import urllib.parse as up, urllib.request as ur, urllib.error as ue
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 8888
REDIRECT = f"http://127.0.0.1:{PORT}/callback"
CFG = os.path.join(os.path.expanduser("~"), ".painel_playlist.json")
S = {"verifier": None, "state": None, "token": None, "exp": 0}
ALBUNS = {}  # cache de álbuns já consultados
ID22 = re.compile(r"[A-Za-z0-9]{22}")


class ApiError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code, self.msg = code, msg


def load_cfg():
    try:
        with open(CFG, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_cfg(c):
    with open(CFG, "w", encoding="utf-8") as f:
        json.dump(c, f)


def token_post(data):
    req = ur.Request("https://accounts.spotify.com/api/token", up.urlencode(data).encode(),
                     {"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with ur.urlopen(req, timeout=20) as r:
            return json.load(r)
    except ue.HTTPError as e:
        raise ApiError(e.code, "O Spotify recusou o login. Confira o Client ID e o Redirect URI.")


def store_token(res):
    S["token"], S["exp"] = res["access_token"], time.time() + res.get("expires_in", 3600)
    cfg = load_cfg()
    if res.get("refresh_token"):
        cfg["refresh"] = res["refresh_token"]
        save_cfg(cfg)


def get_token():
    if S["token"] and time.time() < S["exp"] - 30:
        return S["token"]
    cfg = load_cfg()
    if cfg.get("refresh") and cfg.get("client_id"):
        try:
            store_token(token_post({"grant_type": "refresh_token", "refresh_token": cfg["refresh"],
                                    "client_id": cfg["client_id"]}))
            return S["token"]
        except ApiError:
            pass
    raise ApiError(401, "Entre com sua conta do Spotify para continuar.")


def api(path, retry=True):
    url = path if path.startswith("http") else "https://api.spotify.com/v1" + path
    req = ur.Request(url, headers={"Authorization": "Bearer " + get_token()})
    try:
        with ur.urlopen(req, timeout=30) as r:
            return json.load(r)
    except ue.HTTPError as e:
        if e.code == 429 and retry:  # limite de requisições: espera e tenta de novo
            try:
                wait = min(int(e.headers.get("Retry-After", "2")), 8)
            except ValueError:
                wait = 2
            time.sleep(wait)
            return api(path, False)
        try:
            msg = json.load(e)["error"]["message"]
        except Exception:
            msg = str(e.reason)
        raise ApiError(e.code, msg)


def playlist_id(txt):
    m = re.search(r"playlist[/:]([A-Za-z0-9]{10,})", txt) or re.fullmatch(r"\s*([A-Za-z0-9]{22})\s*", txt)
    if not m:
        raise ApiError(400, "Não reconheci esse link. Use o link da playlist copiado do Spotify.")
    return m.group(1)


def fetch_playlist(link):
    pid = playlist_id(link)
    meta = api(f"/playlists/{pid}?fields=name,description,external_urls,owner(display_name,id),images")
    items, path, tried_old = [], f"/playlists/{pid}/items?limit=50", False
    while path and len(items) < 3000:
        try:
            page = api(path)
        except ApiError as e:
            if e.code in (403, 404) and not items:
                if not tried_old:
                    tried_old, path = True, f"/playlists/{pid}/tracks?limit=50"
                    continue
                raise ApiError(e.code, "O Spotify só entrega as faixas de playlists que são suas ou em que você colabora.")
            raise
        items += page.get("items", [])
        path = page.get("next")
    meta["items"] = {"items": items}
    return meta


def fetch_artists(ids):
    """Get Several Artists (até 50 por chamada, em lotes)."""
    ids = [i for i in ids if ID22.fullmatch(i)][:300]
    out = []
    for i in range(0, len(ids), 50):
        out += api("/artists?ids=" + ",".join(ids[i:i + 50])).get("artists") or []
    return {"artists": [a for a in out if a]}


def fetch_album(aid):
    """Get Album + todas as páginas de faixas (Get Album Tracks)."""
    if not ID22.fullmatch(aid):
        raise ApiError(400, "ID de álbum inválido.")
    if aid in ALBUNS:
        return ALBUNS[aid]
    alb = api(f"/albums/{aid}")
    tr = alb.get("tracks") or {}
    items, nxt = tr.get("items", []), tr.get("next")
    while nxt and len(items) < 500:
        page = api(nxt)
        items += page.get("items", [])
        nxt = page.get("next")
    alb["tracks"] = {"items": items}
    ALBUNS[aid] = alb
    return alb


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, body, code=200, ctype="application/json; charset=utf-8", headers=None):
        b = body if isinstance(body, bytes) else (body if isinstance(body, str) else json.dumps(body)).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(b)

    def go(self, url):
        self.send(b"", 302, headers={"Location": url})

    def call(self, fn):
        try:
            self.send(fn())
        except ApiError as e:
            self.send({"error": e.msg, "login": e.code == 401}, e.code if e.code in (400, 401, 403, 404) else 502)
        except Exception as e:
            self.send({"error": "Falha ao buscar os dados: " + str(e)}, 500)

    def do_GET(self):
        u = up.urlparse(self.path)
        q = dict(up.parse_qsl(u.query))
        cfg = load_cfg()
        if u.path == "/":
            self.send(PAGE, ctype="text/html; charset=utf-8")
        elif u.path == "/api/status":
            self.send({"client": bool(cfg.get("client_id")), "logged": bool(cfg.get("refresh")), "redirect": REDIRECT})
        elif u.path == "/login":
            if not cfg.get("client_id"):
                return self.go("/")
            S["verifier"] = secrets.token_urlsafe(64)
            S["state"] = secrets.token_urlsafe(16)
            ch = base64.urlsafe_b64encode(hashlib.sha256(S["verifier"].encode()).digest()).rstrip(b"=").decode()
            self.go("https://accounts.spotify.com/authorize?" + up.urlencode({
                "client_id": cfg["client_id"], "response_type": "code", "redirect_uri": REDIRECT,
                "scope": "playlist-read-private playlist-read-collaborative",
                "code_challenge_method": "S256", "code_challenge": ch, "state": S["state"]}))
        elif u.path == "/callback":
            if q.get("state") != S["state"] or "code" not in q:
                return self.send("Login cancelado ou inválido. Volte e tente de novo.", 400, "text/plain; charset=utf-8")
            try:
                store_token(token_post({"grant_type": "authorization_code", "code": q["code"],
                                        "redirect_uri": REDIRECT, "client_id": cfg["client_id"],
                                        "code_verifier": S["verifier"]}))
            except ApiError as e:
                return self.send(e.msg, 400, "text/plain; charset=utf-8")
            self.go("/")
        elif u.path == "/api/playlist":
            self.call(lambda: fetch_playlist(q.get("url", "")))
        elif u.path == "/api/artists":
            self.call(lambda: fetch_artists([i for i in q.get("ids", "").split(",") if i]))
        elif u.path == "/api/album":
            self.call(lambda: fetch_album(q.get("id", "")))
        else:
            self.send("Não encontrado", 404, "text/plain; charset=utf-8")

    def do_POST(self):
        if self.path == "/api/config":
            n = int(self.headers.get("Content-Length", 0))
            cid = (json.loads(self.rfile.read(n) or b"{}").get("client_id") or "").strip()
            if not re.fullmatch(r"[A-Za-z0-9]{20,}", cid):
                return self.send({"error": "Esse Client ID não parece válido."}, 400)
            save_cfg({"client_id": cid})
            self.send({"ok": True})
        elif self.path == "/api/logout":
            c = load_cfg()
            c.pop("refresh", None)
            save_cfg(c)
            S["token"] = None
            self.send({"ok": True})
        else:
            self.send({"error": "Não encontrado"}, 404)


PAGE = r"""<!DOCTYPE html>
<html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Painel da Playlist (v2, sem lista de faixas)</title>
<style>
:root{--bg:#f2f0f7;--card:#fff;--tx:#1d1530;--mu:#6b6280;--ac:#d62e79;--ac2:#0f8f8a;--bd:#e0dbeb;--bar:#e9e4f2}
@media(prefers-color-scheme:dark){:root{color-scheme:dark;--bg:#150f22;--card:#1e1630;--tx:#efeaf9;--mu:#a399bb;--ac:#ff5fa2;--ac2:#3fd0c9;--bd:#32284a;--bar:#2a2040}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--tx);font:16px/1.5 "Avenir Next","Segoe UI",system-ui,sans-serif}
main{max-width:1000px;margin:0 auto;padding:24px 16px 48px}
h1,h2,.big{font-family:"Avenir Next","Segoe UI",system-ui,sans-serif}
h1{font-size:clamp(2rem,6vw,3.2rem);line-height:1.05;margin:0 0 6px;font-weight:800;letter-spacing:-.02em}
h2{font-size:1.05rem;margin:0 0 14px;font-weight:600}
.sub,.help{color:var(--mu);margin:0 0 16px}.help{font-size:.9rem}
.card{background:var(--card);border:1px solid var(--bd);border-radius:14px;padding:18px}
.stack{display:grid;gap:12px}
input[type=text]{flex:1;min-width:220px;border:1px solid var(--bd);border-radius:10px;background:var(--bg);color:var(--tx);font:inherit;padding:12px}
.row{display:flex;flex-wrap:wrap;gap:10px;align-items:center}
button{font:600 15px inherit;font-family:inherit;border:1px solid var(--bd);background:var(--card);color:var(--tx);padding:11px 18px;border-radius:10px;cursor:pointer}
button.pri{background:var(--ac);border-color:var(--ac);color:#fff}
button:focus-visible,input:focus-visible{outline:3px solid var(--ac2);outline-offset:2px}
.err{color:var(--ac);min-height:1.4em;margin:0}
ol{margin:0;padding-left:20px}li{margin-bottom:6px}code{background:var(--bar);padding:2px 6px;border-radius:5px;font-size:.9em;user-select:all}
.grid{display:grid;gap:14px;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));margin-bottom:14px}
.big{font-size:2rem;font-weight:800;line-height:1.1}.lab{color:var(--mu);font-size:.88rem}
.cols{display:grid;gap:14px;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));margin-bottom:14px}
.bars{display:grid;gap:7px}
.b{display:grid;grid-template-columns:minmax(80px,34%) 1fr 34px;gap:10px;align-items:center;font-size:.92rem}
.b span:first-child{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.b i{display:block;height:12px;border-radius:6px;background:var(--bar);overflow:hidden}
.b i u{display:block;height:100%;background:var(--ac);border-radius:6px}.b.t i u{background:var(--ac2)}
.b em{font-style:normal;text-align:right;color:var(--mu)}
.sc{overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:.92rem}
th,td{text-align:left;padding:8px 10px;border-bottom:1px solid var(--bd);white-space:nowrap}td:first-child{white-space:normal}
th{color:var(--mu);font-weight:600}th.o{cursor:pointer}
.hide{display:none}.top{display:flex;gap:16px;align-items:center;margin-bottom:20px}
.top img{width:96px;height:96px;border-radius:10px;object-fit:cover}
a{color:var(--ac2)}
select{font:inherit;border:1px solid var(--bd);border-radius:10px;background:var(--bg);color:var(--tx);padding:11px}
.chip{padding:6px 12px;font-weight:500;font-size:.88rem;border-radius:999px}
.cur{font-weight:700;line-height:1.25;margin:4px 0}
.b.clk{cursor:pointer}.b.clk:hover span:first-child,.b.clk:focus-visible span:first-child{text-decoration:underline}
.b.w{grid-template-columns:minmax(80px,34%) 1fr 56px}
td:first-child{white-space:nowrap}td.n{white-space:normal;min-width:140px}
img.th{display:block;width:40px;height:40px}
#dupcard{margin-bottom:14px}#dupcard ul{margin:8px 0 0;padding-left:20px}
dialog{max-width:640px;width:calc(100% - 32px);border:1px solid var(--bd);border-radius:14px;background:var(--card);color:var(--tx);padding:20px}
dialog::backdrop{background:rgba(0,0,0,.55)}
.alb-top{display:flex;gap:16px;align-items:flex-start;margin-bottom:12px}.alb-top img{width:140px;height:auto;flex:none}
.alb-top h2{margin:0 0 4px}.alb-top p{margin:0 0 8px}
.tl{max-height:260px;overflow:auto;margin:0 0 12px}.tl li.on{font-weight:700;color:var(--ac2)}
.tb2{margin-bottom:12px}
</style></head><body><main>

<section id="setup" class="card stack hide">
<h1>Configuração (só uma vez)</h1>
<p class="sub">Para ler suas playlists, o Spotify pede um app gratuito de desenvolvedor.</p>
<ol>
<li>Acesse <b>developer.spotify.com/dashboard</b> e clique em <b>Create app</b>.</li>
<li>Em <b>Redirect URI</b>, coloque exatamente: <code id="redir"></code></li>
<li>Em <b>APIs used</b>, marque <b>Web API</b> e salve.</li>
<li>Copie o <b>Client ID</b> do app e cole abaixo.</li>
</ol>
<div class="row"><input type="text" id="cid" placeholder="Client ID" aria-label="Client ID"><button class="pri" id="salvar">Salvar</button></div>
<p class="err" id="e1" role="alert"></p>
</section>

<section id="login" class="card stack hide">
<h1>Painel da playlist</h1>
<p class="sub">Entre com sua conta do Spotify. O login acontece no site oficial e fica salvo só neste computador.</p>
<div class="row"><button class="pri" id="entrar">Entrar com Spotify</button><button id="trocar">Trocar Client ID</button></div>
</section>

<section id="busca" class="card stack hide">
<h1>Painel da playlist</h1>
<p class="sub">Cole o link da playlist para ver os dados.</p>
<div class="row"><input type="text" id="link" placeholder="https://open.spotify.com/playlist/…" aria-label="Link da playlist"><button class="pri" id="analisar">Analisar</button></div>
<p class="err" id="e2" role="alert"></p>
<div class="row" id="recentes"></div>
<p class="help">O Spotify só libera as faixas de playlists que são suas ou em que você colabora. <a href="#" id="sair">Sair da conta</a></p>
</section>

<section id="painel" class="hide">
<div class="top"><img id="capa" alt="Capa da playlist" class="hide"><div><h1 id="nome"></h1><p class="sub" id="dono" style="margin-bottom:4px"></p><p class="sub hide" id="desc" style="margin-bottom:8px"></p><div class="row"><a id="abrir" class="hide" href="#" target="_blank" rel="noopener">Abrir no Spotify</a><button id="atualizar">Atualizar</button></div></div></div>
<div class="grid" id="kpis"></div>
<div class="grid" id="curios" style="grid-template-columns:repeat(auto-fit,minmax(200px,1fr))"></div>
<div class="cols">
<div class="card"><h2>Artistas mais frequentes</h2><div class="bars" id="artistas"></div></div>
<div class="card"><h2>Faixas por década de lançamento</h2><div class="bars" id="decadas"></div></div></div>
<div class="cols">
<div class="card"><h2>Popularidade das faixas</h2><div class="bars" id="popul"></div></div>
<div class="card"><h2>Faixas adicionadas por mês</h2><div class="bars" id="meses"></div></div></div>
<div class="cols">
<div class="card"><h2>Álbuns mais frequentes <span class="lab">(clique para detalhes)</span></h2><div class="bars" id="albuns"></div></div>
<div class="card"><h2>Tipo de lançamento</h2><div class="bars" id="tipos"></div></div></div>
<div class="cols">
<div class="card"><h2>Duração das faixas</h2><div class="bars" id="duracoes"></div></div>
<div class="card"><h2>Gêneros dos artistas</h2><p class="lab" id="gentxt"></p><div class="bars" id="genres"></div>
<h2 id="seght" class="hide" style="margin-top:16px">Artistas com mais seguidores</h2><div class="bars" id="segs"></div>
<p><button id="gen">Carregar gêneros</button></p></div></div>
<div class="card" id="dupcard"><h2>Possíveis faixas repetidas</h2><div id="dups"></div></div>
<p style="margin-top:16px"><button id="voltar">Analisar outra playlist</button></p>
</section>
<p class="help" style="margin-top:24px">Dados e imagens fornecidos pelo Spotify. Capas exibidas sem alteração. · versão v2 (sem lista de faixas)</p>
<dialog id="dlg"><div id="dlgc"></div><p style="margin:0"><button id="fechar">Fechar</button></p></dialog>
</main>
<script>
const $=id=>document.getElementById(id);
const esc=s=>String(s==null?"":s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
let faixas=[];
function tela(id){["setup","login","busca","painel"].forEach(x=>$(x).classList.toggle("hide",x!==id))}
async function inicio(){
  const s=await (await fetch("/api/status")).json();
  $("redir").textContent=s.redirect;
  tela(!s.client?"setup":!s.logged?"login":"busca");
}
$("salvar").onclick=async()=>{
  const r=await fetch("/api/config",{method:"POST",body:JSON.stringify({client_id:$("cid").value})});
  const j=await r.json();$("e1").textContent=j.error||"";if(r.ok)inicio();
};
$("entrar").onclick=()=>location.href="/login";
$("trocar").onclick=()=>tela("setup");
$("sair").onclick=async e=>{e.preventDefault();await fetch("/api/logout",{method:"POST"});inicio()};
$("voltar").onclick=()=>tela("busca");
$("link").onkeydown=e=>{if(e.key==="Enter")$("analisar").click()};
$("analisar").onclick=()=>analisar();
$("atualizar").onclick=()=>{tela("busca");analisar()};
const sp=u=>typeof u==="string"&&u.startsWith("https://open.spotify.com/")?u:null;
const img=u=>typeof u==="string"&&u.startsWith("https://")?u:null;
const TIPOS={album:"Álbum",single:"Single",compilation:"Coletânea"};
function recentes(){
  const el=$("recentes");el.textContent="";
  let r=[];try{r=JSON.parse(localStorage.getItem("pp_recentes")||"[]")}catch(e){}
  r.forEach(x=>{const b=document.createElement("button");b.className="chip";b.textContent=x.nome;b.title=x.url;
    b.onclick=()=>{$("link").value=x.url;analisar()};el.appendChild(b)});
}
function lembrar(url,nome){
  try{
    const r=JSON.parse(localStorage.getItem("pp_recentes")||"[]").filter(x=>x.url!==url);
    r.unshift({url,nome});localStorage.setItem("pp_recentes",JSON.stringify(r.slice(0,6)));
  }catch(e){}
  recentes();
}
async function analisar(){
  $("e2").textContent="Buscando…";$("analisar").disabled=true;
  try{
    const r=await fetch("/api/playlist?url="+encodeURIComponent($("link").value));
    const d=await r.json();
    if(d.error){$("e2").textContent=d.error;if(d.login)inicio();return}
    $("e2").textContent="";
    if(render(d))lembrar($("link").value.trim(),d.name||"Playlist");
  }catch(e){$("e2").textContent="Não consegui falar com o script. Ele ainda está rodando?"}
  finally{$("analisar").disabled=false}
}
function extrair(d){
  const out=[];
  for(const e of (d.items&&d.items.items)||[]){
    const t=e&&(e.item||e.track);
    if(!t||t.type==="episode")continue;
    const al=t.album||{},im=al.images||[],ar=t.artists||[];
    out.push({id:t.id||null,url:sp(t.external_urls&&t.external_urls.spotify),nome:t.name||"Sem título",
      artistas:ar.map(a=>a.name),artistaIds:ar.map(a=>a.id).filter(Boolean),artista:(ar[0]&&ar[0].name)||"",
      album:al.name||"",albumId:al.id||null,albumTipo:al.album_type||null,
      capa:im.length?img(im[im.length-1].url):null,
      ano:parseInt((al.release_date||"").slice(0,4))||null,dur:t.duration_ms||0,
      pop:typeof t.popularity==="number"?t.popularity:null,exp:!!t.explicit,add:e.added_at||null});
  }
  return out;
}
const dur=ms=>{const s=Math.round(ms/1000);return Math.floor(s/60)+":"+String(s%60).padStart(2,"0")};
const durLonga=ms=>{const m=Math.round(ms/60000);return m>=60?Math.floor(m/60)+" h "+(m%60)+" min":m+" min"};
const contar=a=>{const m={};a.forEach(x=>{if(x!=null&&x!=="")m[x]=(m[x]||0)+1});return m};
const dataBr=s=>s?s.slice(0,10).split("-").reverse().join("/"):"–";
function barras(el,p,cls,clk){
  if(!p.length){el.innerHTML='<span class="lab">O Spotify não enviou esse dado.</span>';return}
  const mx=Math.max(...p.map(x=>x[1]))||1;
  el.innerHTML=p.map(x=>{
    const at=clk&&x[2]?` data-id="${esc(x[2])}" role="button" tabindex="0"`:"";
    return `<div class="b ${cls||""}${clk?" clk":""}"${at}><span title="${esc(x[0])}">${esc(x[0])}</span><i><u style="width:${Math.max(3,x[1]/mx*100)}%"></u></i><em>${esc(x[3]!=null?x[3]:x[1])}</em></div>`}).join("");
}
function curiosidades(){
  const cA=faixas.filter(f=>f.ano),cP=faixas.filter(f=>f.pop!=null);
  const ext=(a,fn,mx)=>a.length?a.reduce((x,y)=>(mx?fn(y)>fn(x):fn(y)<fn(x))?y:x):null;
  const it=[["Faixa mais longa",ext(faixas,f=>f.dur,1),f=>dur(f.dur)],["Faixa mais curta",ext(faixas,f=>f.dur,0),f=>dur(f.dur)],
    ["Mais antiga",ext(cA,f=>f.ano,0),f=>f.ano],["Mais recente",ext(cA,f=>f.ano,1),f=>f.ano],
    ["Mais popular",ext(cP,f=>f.pop,1),f=>"popularidade "+f.pop],["Menos popular",ext(cP,f=>f.pop,0),f=>"popularidade "+f.pop]];
  $("curios").innerHTML=it.filter(x=>x[1]).map(x=>`<div class="card"><div class="lab">${esc(x[0])}</div><div class="cur">${esc(x[1].nome)}</div><div class="lab">${esc(x[1].artista)} · ${esc(x[2](x[1]))}</div></div>`).join("");
}
function duplicadas(){
  const m={},n=s=>s.toLowerCase().trim();
  faixas.forEach(f=>{const k=n(f.nome)+"|"+n(f.artista);(m[k]=m[k]||[]).push(f)});
  const d=Object.values(m).filter(x=>x.length>1).sort((a,b)=>b.length-a.length);
  $("dups").innerHTML=d.length
    ?`<p class="lab">${d.length} grupo(s) com mesmo nome e mesmo artista (podem ser versões diferentes).</p><ul>`+d.slice(0,15).map(x=>`<li>${esc(x[0].nome)} — ${esc(x[0].artista)} <span class="lab">(×${x.length})</span></li>`).join("")+"</ul>"
    :'<span class="lab">Nenhuma faixa repetida.</span>';
}
function render(d){
  faixas=extrair(d);
  if(!faixas.length){$("e2").textContent="A playlist não tem faixas visíveis.";return false}
  $("nome").textContent=d.name||"Playlist";
  const dono=d.owner&&(d.owner.display_name||d.owner.id);$("dono").textContent=dono?"Criada por "+dono:"";
  const ds=d.description?new DOMParser().parseFromString(d.description,"text/html").documentElement.textContent.trim():"";
  $("desc").textContent=ds;$("desc").classList.toggle("hide",!ds);
  const ab=sp(d.external_urls&&d.external_urls.spotify);$("abrir").classList.toggle("hide",!ab);if(ab)$("abrir").href=ab;
  const cp=d.images&&d.images[0]&&img(d.images[0].url);$("capa").classList.toggle("hide",!cp);if(cp)$("capa").src=cp;
  const art=contar(faixas.flatMap(f=>f.artistas));
  const pops=faixas.filter(f=>f.pop!=null).map(f=>f.pop),anos=faixas.filter(f=>f.ano).map(f=>f.ano);
  const k=[[faixas.length,"faixas"],[durLonga(faixas.reduce((a,f)=>a+f.dur,0)),"de música"],
   [dur(faixas.reduce((a,f)=>a+f.dur,0)/faixas.length),"duração média"],[Object.keys(art).length,"artistas diferentes"],
   [pops.length?Math.round(pops.reduce((a,b)=>a+b,0)/pops.length):"–","popularidade média"],
   [Math.round(faixas.filter(f=>f.exp).length/faixas.length*100)+"%","faixas explícitas"],
   [anos.length?Math.min(...anos)+"–"+Math.max(...anos):"–","anos de lançamento"]];
  $("kpis").innerHTML=k.map(x=>`<div class="card"><div class="big">${esc(x[0])}</div><div class="lab">${esc(x[1])}</div></div>`).join("");
  curiosidades();
  barras($("artistas"),Object.entries(art).sort((a,b)=>b[1]-a[1]).slice(0,10));
  barras($("decadas"),Object.entries(contar(anos.map(a=>Math.floor(a/10)*10+"s"))).sort((a,b)=>a[0]<b[0]?-1:1),"t");
  const fx=[["0–19",0],["20–39",0],["40–59",0],["60–79",0],["80–100",0]];
  pops.forEach(p=>fx[Math.min(4,Math.floor(p/20))][1]++);barras($("popul"),pops.length?fx:[]);
  barras($("meses"),Object.entries(contar(faixas.map(f=>f.add&&f.add.slice(0,7)))).sort((a,b)=>a[0]<b[0]?-1:1).slice(-12).map(p=>[p[0].slice(5)+"/"+p[0].slice(0,4),p[1]]),"t");
  const al={},nm={};faixas.forEach(f=>{if(f.albumId){al[f.albumId]=(al[f.albumId]||0)+1;nm[f.albumId]=f.album}});
  barras($("albuns"),Object.entries(al).sort((a,b)=>b[1]-a[1]).slice(0,10).map(([id,n])=>[nm[id],n,id]),"",true);
  barras($("tipos"),Object.entries(contar(faixas.map(f=>f.albumTipo))).sort((a,b)=>b[1]-a[1]).map(p=>[TIPOS[p[0]]||p[0],p[1]]),"t");
  const fd=[["Menos de 2 min",0],["2–3 min",0],["3–4 min",0],["4–5 min",0],["5 min ou mais",0]];
  faixas.forEach(f=>fd[Math.min(4,Math.max(0,Math.floor(f.dur/60000)-1))][1]++);barras($("duracoes"),fd);
  duplicadas();
  $("genres").textContent="";$("segs").textContent="";$("seght").classList.add("hide");
  $("gentxt").textContent="Busca os gêneros dos artistas mais frequentes (até 300).";$("gen").disabled=false;$("gen").classList.remove("hide");
  tela("painel");window.scrollTo(0,0);return true;
}
$("albuns").addEventListener("click",e=>{const b=e.target.closest(".b[data-id]");if(b)abrirAlbum(b.dataset.id)});
$("albuns").addEventListener("keydown",e=>{const b=e.target.closest(".b[data-id]");if(b&&(e.key==="Enter"||e.key===" ")){e.preventDefault();abrirAlbum(b.dataset.id)}});
async function abrirAlbum(id){
  const dl=$("dlg"),c=$("dlgc");c.innerHTML='<p class="lab">Carregando…</p>';if(!dl.open)dl.showModal();
  try{
    const r=await fetch("/api/album?id="+encodeURIComponent(id)),a=await r.json();
    if(a.error){c.innerHTML='<p class="err">'+esc(a.error)+"</p>";if(a.login){dl.close();inicio()}return}
    const meus=new Set(faixas.map(f=>f.id).filter(Boolean)),tr=(a.tracks&&a.tracks.items)||[],na=tr.filter(t=>meus.has(t.id)).length;
    const im=a.images||[],cap=im.length&&img((im[1]||im[0]).url),ab=sp(a.external_urls&&a.external_urls.spotify);
    c.innerHTML=`<div class="alb-top">${cap?`<img src="${esc(cap)}" alt="Capa de ${esc(a.name)}">`:""}<div><h2 style="font-size:1.4rem">${esc(a.name)}</h2>
<p class="sub">${esc((a.artists||[]).map(x=>x.name).join(", "))}</p>
<p class="lab">${esc(TIPOS[a.album_type]||a.album_type||"")} · ${esc(a.release_date||"")} · ${esc(a.total_tracks||tr.length)} faixas${a.label?" · "+esc(a.label):""}</p>
<p><b>Na playlist:</b> ${na} de ${tr.length} faixas (${tr.length?Math.round(na/tr.length*100):0}%)</p>
${ab?`<a href="${esc(ab)}" target="_blank" rel="noopener">Abrir no Spotify</a>`:""}</div></div>
<ol class="tl">${tr.map(t=>`<li class="${meus.has(t.id)?"on":""}">${esc(t.name)} <span class="lab">${dur(t.duration_ms||0)}${meus.has(t.id)?" · na playlist":""}</span></li>`).join("")}</ol>
<p class="help">${esc(((a.copyrights||[])[0]||{}).text||"")}</p>`;
  }catch(e){c.innerHTML='<p class="err">Não consegui carregar o álbum.</p>'}
}
$("fechar").onclick=()=>$("dlg").close();
$("dlg").addEventListener("click",e=>{if(e.target===$("dlg"))$("dlg").close()});
$("gen").onclick=async()=>{
  const cont=contar(faixas.flatMap(f=>f.artistaIds));
  const ids=Object.keys(cont).sort((a,b)=>cont[b]-cont[a]).slice(0,300);
  if(!ids.length){$("gentxt").textContent="Nenhum artista com ID disponível.";return}
  $("gen").disabled=true;$("gentxt").textContent="Buscando…";
  try{
    const r=await fetch("/api/artists?ids="+ids.join(",")),d=await r.json();
    if(d.error){$("gentxt").textContent=d.error;if(d.login)inicio();$("gen").disabled=false;return}
    const as=d.artists||[],g={};
    as.forEach(a=>(a.genres||[]).forEach(x=>{g[x]=(g[x]||0)+(cont[a.id]||1)}));
    const gp=Object.entries(g).sort((a,b)=>b[1]-a[1]).slice(0,10);
    $("gentxt").textContent=gp.length?"Gêneros por número de faixas (artistas com vários gêneros contam em cada um).":"O Spotify não enviou gêneros para esses artistas (campo marcado como descontinuado na API).";
    if(gp.length)barras($("genres"),gp,"t");
    const nf=new Intl.NumberFormat("pt-BR",{notation:"compact"});
    const sg=as.filter(a=>a.followers&&typeof a.followers.total==="number"&&a.followers.total>0).sort((a,b)=>b.followers.total-a.followers.total).slice(0,8);
    if(sg.length){$("seght").classList.remove("hide");barras($("segs"),sg.map(a=>[a.name,a.followers.total,null,nf.format(a.followers.total)]),"w")}
    $("gen").classList.add("hide");
  }catch(e){$("gentxt").textContent="Não consegui buscar os artistas.";$("gen").disabled=false}
};
recentes();
inicio();
</script></body></html>"""


if __name__ == "__main__":
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    except OSError:
        raise SystemExit(f"A porta {PORT} já está em uso. Feche o outro programa e tente de novo.")
    url = f"http://127.0.0.1:{PORT}"
    print(f"Painel rodando em {url}  (Ctrl+C para parar)")
    threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nEncerrado.")
