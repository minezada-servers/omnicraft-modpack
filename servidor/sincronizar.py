#!/usr/bin/env python3
"""Atualiza o servidor OmniCraft na LuraHost (painel Pterodactyl) a partir deste repositório.

Só troca o que mudou:
  - mods/: apaga do servidor os .jar que saíram do pack e envia os novos ou alterados
    (menos os que estão em servidor/somente-cliente.txt);
  - config/, kubejs/ e defaultconfigs/: se algo mudou, envia tudo num zip e descompacta
    por cima (arquivos que só existem no servidor ficam como estão);
  - o mundo, server.properties, ops, whitelist etc. nunca são tocados.

Se o servidor estiver ligado: avisa no chat, desliga, atualiza e liga de novo.
Se estiver desligado: atualiza e deixa desligado (use --ligar para ligar no fim).

Variáveis de ambiente (segredos do GitHub):
  LURA_PAINEL_URL   endereço do painel, ex.: https://painel.lurahosting.com.br
  LURA_API_KEY      chave de API da conta (Conta > API)
  LURA_SERVIDOR_ID  código do servidor que aparece na URL do painel (/server/xxxxxxxx)

Uso: python3 servidor/sincronizar.py [--pack .] [--aviso 60] [--simular] [--forcar] [--ligar]
Só usa a biblioteca padrão do Python 3.
"""
import argparse
import fnmatch
import hashlib
import io
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile

PASTAS_CONFIG = ["config", "kubejs", "defaultconfigs"]
IGNORAR = ["*.bak", "*.log", ".DS_Store", "Thumbs.db", "*.pw.toml"]
MANIFESTO = "/omnicraft-sync.json"
ZIP_CONFIG = "omnicraft-config.zip"


def log(msg):
    print(msg, flush=True)


# ---------------------------------------------------------------- painel


class Painel:
    def __init__(self, url, chave, servidor):
        self.base = url.rstrip("/") + "/api/client/servers/" + servidor
        self.chave = chave

    def _req(self, metodo, caminho, corpo=None, bruto=None, tipo=None, tentativas=4):
        url = caminho if caminho.startswith("http") else self.base + caminho
        dados = None
        headers = {"Accept": "application/json", "Authorization": "Bearer " + self.chave,
                   "User-Agent": "omnicraft-sync"}
        if corpo is not None:
            dados = json.dumps(corpo).encode()
            headers["Content-Type"] = "application/json"
        elif bruto is not None:
            dados = bruto
            headers["Content-Type"] = tipo or "text/plain"
        for n in range(tentativas):
            req = urllib.request.Request(url, data=dados, method=metodo, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=600) as r:
                    return r.status, r.read()
            except urllib.error.HTTPError as e:
                texto = e.read()
                if e.code == 403 and b"cloudflare" in texto.lower():
                    ray = e.headers.get("CF-RAY", "?")
                    texto = (f"bloqueado pelo firewall (Cloudflare) da LuraHost antes de chegar ao painel. "
                             f"Ray ID: {ray}. URL: {metodo} {url.split('?')[0]}").encode()
                if e.code in (429, 500, 502, 503, 504) and n < tentativas - 1:
                    time.sleep(3 * (n + 1))
                    continue
                return e.code, texto
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                if n < tentativas - 1:
                    time.sleep(3 * (n + 1))
                    continue
                raise SystemExit(f"Sem conexão com o painel: {e}")

    def _ok(self, resp, oque):
        status, texto = resp
        if status >= 300:
            raise SystemExit(f"Erro do painel ao {oque}: HTTP {status} {texto[:400]!r}")
        return texto

    def estado(self):
        t = self._ok(self._req("GET", "/resources"), "ler o estado do servidor")
        return json.loads(t)["attributes"]["current_state"]

    def listar(self, pasta):
        st, t = self._req("GET", "/files/list?directory=" + urllib.parse.quote(pasta))
        if st == 404:
            return None
        self._ok((st, t), f"listar {pasta}")
        return {f["attributes"]["name"]: f["attributes"] for f in json.loads(t)["data"]}

    def ler(self, arquivo):
        st, t = self._req("GET", "/files/contents?file=" + urllib.parse.quote(arquivo))
        if st == 404:
            return None
        return self._ok((st, t), f"ler {arquivo}")

    def escrever(self, arquivo, conteudo):
        self._ok(self._req("POST", "/files/write?file=" + urllib.parse.quote(arquivo),
                           bruto=conteudo), f"escrever {arquivo}")

    def criar_pasta(self, raiz, nome):
        self._req("POST", "/files/create-folder", {"root": raiz, "name": nome})

    def apagar(self, raiz, arquivos):
        for i in range(0, len(arquivos), 50):
            self._ok(self._req("POST", "/files/delete", {"root": raiz, "files": arquivos[i:i + 50]}),
                     f"apagar arquivos em {raiz}")

    def enviar(self, pasta, nome, dados):
        """Envia um arquivo pela URL assinada do painel (uma URL nova por arquivo)."""
        t = self._ok(self._req("GET", "/files/upload"), "pedir URL de envio")
        url = json.loads(t)["attributes"]["url"]
        url += ("&" if "?" in url else "?") + "directory=" + urllib.parse.quote(pasta)
        fronteira = "----omnicraft" + uuid.uuid4().hex
        nome_seguro = nome.replace('"', "%22")
        corpo = (f"--{fronteira}\r\nContent-Disposition: form-data; name=\"files\"; "
                 f"filename=\"{nome_seguro}\"\r\nContent-Type: application/octet-stream\r\n\r\n").encode()
        corpo += dados + f"\r\n--{fronteira}--\r\n".encode()
        st, txt = self._req("POST", url, bruto=corpo, tipo="multipart/form-data; boundary=" + fronteira)
        if st >= 300:
            if st == 413:
                raise SystemExit(f"{nome} é grande demais para o envio do painel ({len(dados) // 2**20} MB). "
                                 "Envie este arquivo à mão pelo FTP e rode de novo.")
            raise SystemExit(f"Erro ao enviar {nome}: HTTP {st} {txt[:300]!r}")

    def descompactar(self, raiz, arquivo):
        self._ok(self._req("POST", "/files/decompress", {"root": raiz, "file": arquivo}),
                 f"descompactar {arquivo}")

    def comando(self, cmd):
        self._req("POST", "/command", {"command": cmd}, tentativas=1)

    def energia(self, sinal):
        self._ok(self._req("POST", "/power", {"signal": sinal}), f"enviar '{sinal}'")


# ---------------------------------------------------------------- pack local


def sha256(dados):
    return hashlib.sha256(dados).hexdigest()


def ignorado(nome, padroes):
    n = nome.lower()
    return any(fnmatch.fnmatch(n, p.lower()) for p in padroes)


def mods_locais(pack):
    padroes = []
    lista = os.path.join(pack, "servidor", "somente-cliente.txt")
    if os.path.exists(lista):
        with open(lista, encoding="utf-8") as f:
            padroes = [l.strip() for l in f if l.strip() and not l.lstrip().startswith("#")]
    mods = {}
    for nome in sorted(os.listdir(os.path.join(pack, "mods"))):
        caminho = os.path.join(pack, "mods", nome)
        if not nome.endswith(".jar") or not os.path.isfile(caminho):
            continue
        if ignorado(nome, padroes):
            continue
        with open(caminho, "rb") as f:
            mods[nome] = {"sha256": sha256(f.read()), "tamanho": os.path.getsize(caminho)}
    return mods


def zip_config(pack):
    """Zip determinístico de config/kubejs/defaultconfigs e o hash do conteúdo."""
    arquivos = []
    for pasta in PASTAS_CONFIG:
        raiz = os.path.join(pack, pasta)
        for dirpath, dirs, files in os.walk(raiz):
            dirs.sort()
            for nome in sorted(files):
                if ignorado(nome, IGNORAR):
                    continue
                completo = os.path.join(dirpath, nome)
                arquivos.append(os.path.relpath(completo, pack).replace(os.sep, "/"))
    buf = io.BytesIO()
    h = hashlib.sha256()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in arquivos:
            with open(os.path.join(pack, rel), "rb") as f:
                dados = f.read()
            h.update(rel.encode() + b"\0" + sha256(dados).encode() + b"\n")
            info = zipfile.ZipInfo(rel, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, dados)
    return buf.getvalue(), h.hexdigest(), len(arquivos)


# ---------------------------------------------------------------- principal


def esperar_estado(painel, desejado, limite):
    fim = time.time() + limite
    while time.time() < fim:
        if painel.estado() == desejado:
            return True
        time.sleep(5)
    return False


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pack", default=".", help="pasta do modpack (raiz do repositório)")
    ap.add_argument("--aviso", type=int, default=60, help="segundos de aviso no chat antes de reiniciar")
    ap.add_argument("--simular", action="store_true", help="só mostra o que faria")
    ap.add_argument("--forcar", action="store_true", help="reenvia tudo, mesmo sem mudanças")
    ap.add_argument("--ligar", action="store_true", help="liga o servidor no fim mesmo se estava desligado")
    a = ap.parse_args()

    faltando = [v for v in ("LURA_PAINEL_URL", "LURA_API_KEY", "LURA_SERVIDOR_ID") if not os.environ.get(v)]
    if faltando:
        raise SystemExit("Faltam os segredos: " + ", ".join(faltando) +
                         " (GitHub > Settings > Secrets and variables > Actions).")
    painel = Painel(os.environ["LURA_PAINEL_URL"], os.environ["LURA_API_KEY"], os.environ["LURA_SERVIDOR_ID"])

    log(f"Painel respondeu. Estado do servidor: {painel.estado()}.")
    locais = mods_locais(a.pack)
    zcfg, hash_cfg, n_cfg = zip_config(a.pack)
    log(f"Pack: {len(locais)} mods para o servidor, {n_cfg} arquivos de config/kubejs/defaultconfigs.")

    bruto = painel.ler(MANIFESTO)
    manifesto = {}
    if bruto:
        try:
            manifesto = json.loads(bruto)
        except ValueError:
            manifesto = {}
    remotos = painel.listar("/mods") or {}
    jars_remotos = {n: v for n, v in remotos.items() if v.get("is_file", True) and n.endswith(".jar")}
    mods_man = manifesto.get("mods", {})

    apagar = sorted(n for n in jars_remotos if n not in locais)
    enviar = []
    for nome, info in locais.items():
        if a.forcar or nome not in jars_remotos:
            enviar.append(nome)
        elif nome in mods_man:
            if mods_man[nome] != info["sha256"] or jars_remotos[nome].get("size") != info["tamanho"]:
                enviar.append(nome)
        elif jars_remotos[nome].get("size") != info["tamanho"]:
            enviar.append(nome)
    mudou_cfg = a.forcar or manifesto.get("config") != hash_cfg

    log(f"Servidor: {len(jars_remotos)} mods. Sair: {len(apagar)}. Entrar/atualizar: {len(enviar)}. "
        f"Configs: {'mudaram' if mudou_cfg else 'iguais'}.")
    for n in apagar:
        log(f"  - {n}")
    for n in enviar:
        log(f"  + {n}")
    if not apagar and not enviar and not mudou_cfg:
        log("Nada para atualizar. O servidor já está igual ao modpack.")
        return
    if a.simular:
        log("Simulação: nada foi alterado.")
        return

    estado = painel.estado()
    estava_ligado = estado in ("running", "starting")
    log(f"Estado do servidor: {estado}.")
    if estado == "running" and a.aviso > 0:
        restante = a.aviso
        for marca in sorted({a.aviso, 30, 10}, reverse=True):
            if marca > a.aviso:
                continue
            time.sleep(restante - marca)
            restante = marca
            painel.comando(f"say §e[OmniCraft] §fO servidor vai reiniciar em {marca}s para atualizar o modpack. "
                           "Depois é só abrir o launcher de novo.")
        time.sleep(restante)
    if estado != "offline":
        painel.comando("save-all")
        time.sleep(5)
        painel.energia("stop")
        log("Desligando o servidor...")
        if not esperar_estado(painel, "offline", 240):
            log("Não desligou em 4 minutos, forçando (kill).")
            painel.energia("kill")
            if not esperar_estado(painel, "offline", 60):
                raise SystemExit("O servidor não desligou. Nada foi alterado.")

    if not remotos:
        painel.criar_pasta("/", "mods")
    if apagar:
        painel.apagar("/mods", apagar)
        log(f"Apagados {len(apagar)} mods antigos.")
    for i, nome in enumerate(enviar, 1):
        with open(os.path.join(a.pack, "mods", nome), "rb") as f:
            dados = f.read()
        log(f"Enviando [{i}/{len(enviar)}] {nome} ({len(dados) // 1024} KB)")
        painel.enviar("/mods", nome, dados)
    if enviar:
        conferir = painel.listar("/mods") or {}
        ruins = [n for n in enviar if conferir.get(n, {}).get("size") != locais[n]["tamanho"]]
        if ruins:
            raise SystemExit("Estes mods não chegaram inteiros no servidor: " + ", ".join(ruins))
    if mudou_cfg:
        log(f"Enviando configs ({len(zcfg) // 1024} KB) e descompactando...")
        painel.enviar("/", ZIP_CONFIG, zcfg)
        painel.descompactar("/", ZIP_CONFIG)
        painel.apagar("/", [ZIP_CONFIG])

    novo = {"mods": {n: v["sha256"] for n, v in locais.items()}, "config": hash_cfg,
            "commit": os.environ.get("GITHUB_SHA", ""), "quando": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())}
    painel.escrever(MANIFESTO, json.dumps(novo, indent=1).encode())

    if estava_ligado or a.ligar:
        painel.energia("start")
        log("Servidor ligando. Leva uns 2 minutos até aceitar jogadores.")
    else:
        log("O servidor estava desligado e continua desligado.")
    log("Atualização concluída.")


if __name__ == "__main__":
    main()
