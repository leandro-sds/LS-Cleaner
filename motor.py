# -*- coding: utf-8 -*-
"""
Motor de limpeza do LS Cleaner (sem interface gráfica).

Princípios de segurança:
- Sempre analisa primeiro; só apaga o que foi analisado e confirmado.
- Nunca segue links simbólicos / junctions / arquivos do OneDrive na nuvem.
- Recusa limpar pastas importantes, mesmo que variáveis do sistema estejam erradas.
- Arquivos em uso são pulados.
- Limpezas do sistema (atualizações, Windows.old) usam as ferramentas oficiais
  do próprio Windows (Limpeza de Disco e DISM), nunca apagamento manual.
- Bancos de dados dos navegadores só são alterados com o navegador fechado,
  dentro de transação (ou tudo da certo, ou nada muda) e depois de conferir
  que o banco está íntegro.
"""

import os
import re
import sys
import stat
import json
import time
import shutil
import sqlite3
import fnmatch
import datetime
import subprocess
import ctypes
from ctypes import wintypes

try:
    import winreg
except ImportError:          # permite importar fora do Windows (testes)
    winreg = None

APP_NOME = "LS Cleaner"
APP_VERSAO = "1.0.5"
URL_COLABORE = "https://leandross.com.br/colabore/"
URL_PROGRAMA = "https://leandross.com.br/programas/ls-cleaner/"
APP_AUTOR = "Leandro Souza"
# True quando roda como programa compilado (Nuitka ou PyInstaller), e nao pelo Python
COMPILADO = bool(getattr(sys, "frozen", False) or "__compiled__" in globals())

IS_WIN = sys.platform == "win32"

FILE_ATTRIBUTE_HIDDEN = 0x2
FILE_ATTRIBUTE_SYSTEM = 0x4
FILE_ATTRIBUTE_REPARSE_POINT = 0x400
CREATE_NO_WINDOW = 0x08000000

UMA_HORA = 3600
UM_DIA = 24 * 3600
SETE_DIAS = 7 * UM_DIA

ADMIN = False
MANTER_SITES = []     # dominios cujos cookies sao mantidos
ANDAMENTO = None      # funcao chamada com o progresso de ferramentas demoradas


def andamento(texto):
    if ANDAMENTO:
        try:
            ANDAMENTO(texto)
        except Exception:
            pass


# ----------------------------------------------------------------------
# Utilitarios do Windows
# ----------------------------------------------------------------------

def eh_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


FOLDERID = {
    "Profile": "{5E6C858F-0E22-4760-9AFE-EA3317B67173}",
    "Documents": "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}",
    "Desktop": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}",
    "Downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
    "LocalAppData": "{F1B32785-6FBA-4FCF-9D55-7B8E7F157091}",
    "RoamingAppData": "{3EB685DB-65F9-4CF6-A03A-E3EF65729F3D}",
    "Recent": "{AE50C081-EBD2-438A-8655-8A092E34987A}",
    "Windows": "{F38BF404-1D43-42F2-9305-67DE0B28FC23}",
    "ProgramData": "{62AB5D82-FDC1-4DC3-A9DD-070D1D495D97}",
    "ProgramFiles": "{905E63B6-C1BF-494E-B29C-65B732D3D21A}",
    "ProgramFilesX86": "{7C5A40EF-A0FB-4BFC-874A-C0F2E0B9FA8E}",
    "System": "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}",
    "Startup": "{B97D20BB-F46A-4C97-BA10-5E3608430854}",
    "CommonStartup": "{82A5EA35-D9CD-47C5-9629-E15D2F714E6E}",
}


def pasta_conhecida(nome, reserva=""):
    """Caminho REAL da pasta (funciona mesmo se o usuário moveu
    Documentos, Downloads etc. para outro disco)."""
    try:
        g = _GUID()
        hr = ctypes.windll.ole32.CLSIDFromString(
            ctypes.c_wchar_p(FOLDERID[nome]), ctypes.byref(g))
        if hr != 0:
            return reserva
        ptr = ctypes.c_wchar_p()
        hr = ctypes.windll.shell32.SHGetKnownFolderPath(
            ctypes.byref(g), 0, None, ctypes.byref(ptr))
        try:
            if hr != 0 or not ptr.value:
                return reserva
            return os.path.normpath(ptr.value)
        finally:
            ctypes.windll.ole32.CoTaskMemFree(ptr)
    except Exception:
        return reserva


def pasta_temp_usuario():
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.windll.kernel32.GetTempPathW(1024, buf)
        if n:
            return os.path.normpath(buf.value)
    except Exception:
        pass
    return os.environ.get("TEMP", "")


P = {}


def carregar_pastas():
    env = os.environ
    P["perfil"] = pasta_conhecida("Profile", env.get("USERPROFILE", ""))
    P["documentos"] = pasta_conhecida("Documents")
    P["desktop"] = pasta_conhecida("Desktop")
    P["downloads"] = pasta_conhecida("Downloads")
    P["local"] = pasta_conhecida("LocalAppData", env.get("LOCALAPPDATA", ""))
    P["roaming"] = pasta_conhecida("RoamingAppData", env.get("APPDATA", ""))
    P["recentes"] = pasta_conhecida("Recent")
    P["windows"] = pasta_conhecida("Windows", env.get("SystemRoot", r"C:\Windows"))
    P["programdata"] = pasta_conhecida("ProgramData", env.get("ProgramData", ""))
    P["programfiles"] = pasta_conhecida("ProgramFiles", env.get("ProgramFiles", ""))
    P["programfilesx86"] = pasta_conhecida("ProgramFilesX86", env.get("ProgramFiles(x86)", ""))
    P["system"] = pasta_conhecida("System", os.path.join(P["windows"], "System32"))
    P["startup"] = pasta_conhecida("Startup")
    P["common_startup"] = pasta_conhecida("CommonStartup")
    P["temp"] = pasta_temp_usuario()
    P["drive_sistema"] = os.path.splitdrive(P["windows"])[0] + "\\"


def norm(caminho):
    return os.path.normcase(os.path.abspath(caminho))


PROTEGIDAS = set()


def montar_protegidas():
    PROTEGIDAS.clear()
    for chave in ("perfil", "documentos", "desktop", "downloads", "local",
                  "roaming", "windows", "programdata", "programfiles",
                  "programfilesx86", "system"):
        if P.get(chave):
            PROTEGIDAS.add(norm(P[chave]))


def iniciar():
    """Prepara o motor. Chamar uma vez ao abrir o programa."""
    global ADMIN
    ADMIN = eh_admin()
    carregar_pastas()
    montar_protegidas()
    cfg = ler_config()
    MANTER_SITES[:] = cfg.get("manter_sites", [])


def _caminho_seguro(r):
    drive, resto = os.path.splitdrive(r)
    if resto.strip("\\/") == "":
        return False
    if r.startswith("\\\\"):
        return False
    if r in PROTEGIDAS:
        return False
    for p in PROTEGIDAS:
        if p.startswith(r + os.sep):
            return False
    if r.count(os.sep) < 2:
        return False
    return True


def raiz_segura(raiz):
    if not raiz:
        return False
    try:
        return _caminho_seguro(norm(raiz)) and _caminho_seguro(norm(os.path.realpath(raiz)))
    except Exception:
        return False


def dentro_de(caminho, raiz):
    return norm(caminho).startswith(norm(raiz) + os.sep)


def eh_link(st):
    if stat.S_ISLNK(st.st_mode):
        return True
    return bool(getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT)


def rodar(cmd, timeout=None):
    return subprocess.run(cmd, capture_output=True, creationflags=CREATE_NO_WINDOW,
                          timeout=timeout)


def processos_em_execucao():
    nomes = set()
    try:
        r = rodar(["tasklist", "/FO", "CSV", "/NH"], timeout=60)
        texto = r.stdout.decode("latin-1", errors="ignore")
        for linha in texto.splitlines():
            linha = linha.strip()
            if linha.startswith('"'):
                nomes.add(linha[1:].split('"', 1)[0].lower())
    except Exception:
        pass
    return nomes


def servico_rodando(nome):
    try:
        r = rodar(["sc", "query", nome], timeout=60)
        return re.search(rb":\s*4\s", r.stdout) is not None
    except Exception:
        return False


def parar_servico(nome):
    try:
        rodar(["net", "stop", nome, "/y"], timeout=300)
    except Exception:
        pass


def iniciar_servico(nome):
    try:
        rodar(["net", "start", nome], timeout=300)
    except Exception:
        pass


def espaco_livre():
    try:
        return shutil.disk_usage(P["drive_sistema"]).free
    except Exception:
        return 0


def dir_tamanho(raiz, cancelado=lambda: False):
    """Tamanho de uma pasta, só leitura. Retorna (bytes, acesso_negado)."""
    total = 0
    negado = False
    pilha = [raiz]
    while pilha:
        if cancelado():
            break
        p = pilha.pop()
        try:
            with os.scandir(p) as it:
                entradas = list(it)
        except PermissionError:
            negado = True
            continue
        except OSError:
            continue
        for e in entradas:
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if eh_link(st):
                continue
            if stat.S_ISDIR(st.st_mode):
                pilha.append(e.path)
            else:
                total += st.st_size
    return total, negado


# --- Lixeira ----------------------------------------------------------

class SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("i64Size", ctypes.c_longlong),
        ("i64NumItems", ctypes.c_longlong),
    ]


def consultar_lixeira():
    info = SHQUERYRBINFO()
    info.cbSize = ctypes.sizeof(SHQUERYRBINFO)
    hr = ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info))
    if hr != 0:
        return 0, 0
    return int(info.i64NumItems), int(info.i64Size)


def esvaziar_lixeira():
    ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x1 | 0x2 | 0x4)


class SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("wFunc", wintypes.UINT),
        ("pFrom", ctypes.c_void_p),
        ("pTo", ctypes.c_void_p),
        ("fFlags", wintypes.WORD),
        ("fAnyOperationsAborted", wintypes.BOOL),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", ctypes.c_void_p),
    ]


def unidade_fixa(caminho):
    try:
        drive = os.path.splitdrive(os.path.abspath(caminho))[0]
        if not drive or drive.startswith("\\\\"):
            return False
        return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == 3
    except Exception:
        return False


def motivo_bloqueio_lixeira(caminho):
    """Retorna None se pode enviar para a Lixeira, ou o motivo de não poder."""
    if not unidade_fixa(caminho):
        return "fica em disco removível ou de rede, onde não existe Lixeira"
    r = norm(caminho)
    resto = os.path.splitdrive(r)[1]
    if resto.strip("\\/") == "":
        return "é a raiz de um disco"
    for chave in ("windows", "programfiles", "programfilesx86", "programdata"):
        p = P.get(chave)
        if p and (r == norm(p) or r.startswith(norm(p) + os.sep)):
            return "fica numa pasta do Windows ou de programas instalados"
    if r in PROTEGIDAS:
        return "é uma pasta importante do Windows"
    for p in PROTEGIDAS:
        if p.startswith(r + os.sep):
            return "contém pastas importantes do Windows"
    return None


def enviar_para_lixeira(caminhos, hwnd=None):
    """Envia para a Lixeira (recuperável). Se algum item for grande demais
    para a Lixeira, o próprio Windows avisa antes de apagar de vez."""
    if not caminhos:
        return True
    texto = "\0".join(caminhos) + "\0\0"
    buf = ctypes.create_unicode_buffer(texto, len(texto))
    op = SHFILEOPSTRUCTW()
    op.hwnd = hwnd
    op.wFunc = 3                                 # FO_DELETE
    op.pFrom = ctypes.addressof(buf)
    op.pTo = None
    op.fFlags = 0x40 | 0x10 | 0x4000             # ALLOWUNDO | NOCONFIRMATION | WANTNUKEWARNING
    r = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    return r == 0 and not op.fAnyOperationsAborted


def abrir_no_explorador(caminho):
    try:
        if os.path.isdir(caminho):
            subprocess.Popen(["explorer", caminho])
        else:
            subprocess.Popen(["explorer", "/select,", caminho])
    except Exception:
        pass


def fmt_tamanho(n):
    n = float(n)
    for unidade in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1024 or unidade == "TB":
            if unidade == "bytes":
                return "%d bytes" % int(n)
            return ("%.1f %s" % (n, unidade)).replace(".", ",")
        n /= 1024.0


# ----------------------------------------------------------------------
# Configuracao
# ----------------------------------------------------------------------

def pasta_config():
    return os.path.join(P.get("roaming") or os.path.expanduser("~"), "LS Cleaner")


def ler_config():
    try:
        with open(os.path.join(pasta_config(), "config.json"), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def gravar_config(mudancas):
    cfg = ler_config()
    cfg.update(mudancas)
    try:
        os.makedirs(pasta_config(), exist_ok=True)
        with open(os.path.join(pasta_config(), "config.json"), "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def normalizar_dominio(texto):
    d = (texto or "").strip().lower()
    d = re.sub(r"^[a-z]+://", "", d)
    d = d.split("/", 1)[0].split(":", 1)[0].strip(". ")
    if d.startswith("www."):
        d = d[4:]
    return d


def dominio_mantido(host, manter):
    h = (host or "").lstrip(".").lower()
    for d in manter:
        d = normalizar_dominio(d)
        if d and (h == d or h.endswith("." + d)):
            return True
    return False


# ----------------------------------------------------------------------
# Varredura e limpeza de pastas
# ----------------------------------------------------------------------

class Alvo:
    def __init__(self, raiz, padroes=None, recursivo=True, idade_min=0,
                 apagar_pastas_vazias=True, processos=None, programa="",
                 exatos=None, admin=False):
        self.raiz = os.path.normpath(raiz) if raiz else ""
        self.padroes = [p.lower() for p in padroes] if padroes else None
        self.recursivo = recursivo
        self.idade_min = idade_min
        self.apagar_pastas_vazias = apagar_pastas_vazias and not exatos
        self.processos = [p.lower() for p in (processos or [])]
        self.programa = programa
        self.exatos = exatos          # lista de nomes de arquivos exatos (sem varrer a pasta)
        self.admin = admin


def varrer(alvo, arquivos, pastas, cancelado):
    """Preenche 'arquivos' (caminho, tamanho) e 'pastas' (caminho, data).
    Retorna True se o acesso a raiz foi negado."""
    if alvo.exatos:
        for nome in alvo.exatos:
            caminho = os.path.join(alvo.raiz, nome)
            try:
                st = os.lstat(caminho)
            except OSError:
                continue
            if eh_link(st) or not stat.S_ISREG(st.st_mode):
                continue
            arquivos.append((caminho, st.st_size))
        return False

    agora = time.time()
    pilha = [alvo.raiz]
    negado = False
    while pilha:
        if cancelado():
            return negado
        pasta = pilha.pop()
        try:
            with os.scandir(pasta) as it:
                entradas = list(it)
        except PermissionError:
            if pasta == alvo.raiz:
                negado = True
            continue
        except OSError:
            continue
        for e in entradas:
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if eh_link(st):
                continue
            data = max(st.st_mtime, getattr(st, "st_ctime", 0))
            if stat.S_ISDIR(st.st_mode):
                if alvo.recursivo:
                    pilha.append(e.path)
                    pastas.append((e.path, data))
                continue
            if alvo.padroes and not any(
                    fnmatch.fnmatch(e.name.lower(), p) for p in alvo.padroes):
                continue
            if alvo.idade_min and (agora - data) < alvo.idade_min:
                continue
            arquivos.append((e.path, st.st_size))
    return negado


def apagar_arquivo(caminho, raiz):
    if not dentro_de(caminho, raiz):
        return False
    try:
        st = os.lstat(caminho)
    except OSError:
        return False
    if eh_link(st) or stat.S_ISDIR(st.st_mode):
        return False
    try:
        os.remove(caminho)
        return True
    except PermissionError:
        try:
            os.chmod(caminho, stat.S_IWRITE)
            os.remove(caminho)
            return True
        except OSError:
            return False
    except OSError:
        return False


def apagar_pastas_vazias(pastas, raiz, idade_min):
    agora = time.time()
    for caminho, data in sorted(pastas, key=lambda x: len(x[0]), reverse=True):
        if not dentro_de(caminho, raiz):
            continue
        if idade_min and (agora - data) < idade_min:
            continue
        try:
            st = os.lstat(caminho)
            if eh_link(st):
                continue
            os.rmdir(caminho)
        except OSError:
            pass


class Grupo:
    def __init__(self, alvo):
        self.alvo = alvo
        self.arquivos = []
        self.pastas = []


class Resultado:
    def __init__(self, cat):
        self.cat = cat
        self.grupos = []
        self.total = 0
        self.itens = 0
        self.avisos = []
        self.pulado = False
        self.texto_custom = None
        self.extra = {}

    def texto(self):
        if self.pulado:
            return "%s: %s" % (self.cat.nome, "; ".join(self.avisos))
        if self.texto_custom:
            base = "%s: %s" % (self.cat.nome, self.texto_custom)
        elif self.cat.tipo == "lixeira":
            base = "%s: %d item(ns), %s" % (self.cat.nome, self.itens, fmt_tamanho(self.total))
        else:
            base = "%s: %d arquivo(s), %s" % (self.cat.nome, self.itens, fmt_tamanho(self.total))
        if self.avisos:
            base += " (" + "; ".join(self.avisos) + ")"
        return base


class Categoria:
    def __init__(self, chave, grupo, nome, descricao, alvos=None, padrao=True,
                 admin=False, processos=None, programa="", servicos=None,
                 tipo="pastas", f_analisar=None, f_limpar=None, demorado=False):
        self.chave = chave
        self.grupo = grupo
        self.nome = nome
        self.descricao = descricao
        self.alvos = alvos or (lambda: [])
        self.padrao = padrao
        self.admin = admin
        self.processos = [p.lower() for p in (processos or [])]
        self.programa = programa
        self.servicos = servicos or []
        self.tipo = tipo
        self.f_analisar = f_analisar
        self.f_limpar = f_limpar
        self.demorado = demorado

    def analisar(self, em_exec, cancelado):
        r = Resultado(self)
        if self.admin and not ADMIN:
            r.pulado = True
            r.avisos.append("precisa do modo administrador")
            return r
        if any(p in em_exec for p in self.processos):
            r.pulado = True
            r.avisos.append("pulado porque o %s está aberto; feche e analise de novo" % self.programa)
            return r
        if self.tipo == "lixeira":
            r.itens, r.total = consultar_lixeira()
            return r
        if self.tipo == "custom":
            return self.f_analisar(self, r, em_exec, cancelado)

        pulados = set()
        negado = False
        so_admin = False
        for alvo in self.alvos():
            if cancelado():
                break
            if alvo.admin and not ADMIN:
                if alvo.raiz and (os.path.isdir(alvo.raiz) if not alvo.exatos else
                                  any(os.path.exists(os.path.join(alvo.raiz, n)) for n in alvo.exatos)):
                    so_admin = True
                continue
            if alvo.processos and any(p in em_exec for p in alvo.processos):
                pulados.add(alvo.programa)
                continue
            if not alvo.raiz or not os.path.isdir(alvo.raiz):
                continue
            if not alvo.exatos and not raiz_segura(alvo.raiz):
                r.avisos.append("pasta ignorada por segurança: %s" % alvo.raiz)
                continue
            g = Grupo(alvo)
            if varrer(alvo, g.arquivos, g.pastas, cancelado):
                negado = True
            if g.arquivos or g.pastas:
                r.grupos.append(g)
                r.itens += len(g.arquivos)
                r.total += sum(t for _, t in g.arquivos)
        if pulados:
            r.avisos.append("pulado porque está aberto: " + ", ".join(sorted(pulados)))
        if (negado or so_admin) and not ADMIN:
            r.avisos.append("uma parte só pode ser limpa no modo administrador")
        return r


def limpar_resultado(res, em_exec, cancelado, progresso):
    """Retorna (apagados, falhas, bytes_liberados)."""
    cat = res.cat
    if cat.tipo == "lixeira":
        if res.itens == 0:
            return 0, 0, 0
        antes_itens, antes_tam = consultar_lixeira()
        esvaziar_lixeira()
        depois_itens, depois_tam = consultar_lixeira()
        progresso(1)
        return (max(0, antes_itens - depois_itens), depois_itens,
                max(0, antes_tam - depois_tam))
    if cat.tipo == "custom":
        return cat.f_limpar(res, em_exec, cancelado, progresso)

    religar = []
    for s in cat.servicos:
        if servico_rodando(s):
            parar_servico(s)
            religar.append(s)
    apagados = falhas = liberado = 0
    try:
        for g in res.grupos:
            if g.alvo.processos and any(p in em_exec for p in g.alvo.processos):
                falhas += len(g.arquivos)
                progresso(len(g.arquivos))
                continue
            for caminho, tamanho in g.arquivos:
                if cancelado():
                    return apagados, falhas, liberado
                if apagar_arquivo(caminho, g.alvo.raiz):
                    apagados += 1
                    liberado += tamanho
                else:
                    falhas += 1
                progresso(1)
            if g.alvo.apagar_pastas_vazias:
                apagar_pastas_vazias(g.pastas, g.alvo.raiz, g.alvo.idade_min)
    finally:
        for s in reversed(religar):
            iniciar_servico(s)
    return apagados, falhas, liberado


def linha_resultado(cat, apagados, falhas, liberado, detalhado=True):
    """Texto de uma linha do resultado da limpeza."""
    if getattr(cat, "ultima_linha", None):
        return "%s: %s" % (cat.nome, cat.ultima_linha)
    if cat.chave == "cookies":
        return "%s: %d cookie(s) apagado(s)" % (cat.nome, apagados)
    if cat.tipo == "custom":
        if not apagados:
            return "%s: não concluído" % cat.nome
        if liberado <= 0:
            return "%s: concluído, nada para liberar" % cat.nome
        return "%s: concluído, %s liberados" % (cat.nome, fmt_tamanho(liberado))
    if apagados and liberado <= 0:
        linha = "%s: %d apagado(s), eram arquivos vazios" % (cat.nome, apagados)
    elif not apagados and not falhas:
        linha = "%s: nada para liberar" % cat.nome
    elif not apagados:
        linha = "%s: nada apagado" % cat.nome
    else:
        linha = "%s: %d apagado(s), %s liberados" % (cat.nome, apagados, fmt_tamanho(liberado))
    if falhas:
        linha += (", %d em uso ou protegido(s), deixado(s) como estava(m)" if detalhado
                  else ", %d em uso ou protegido(s)") % falhas
    return linha


def quantidade_passos(res):
    if res.cat.tipo in ("lixeira",):
        return 1
    if res.cat.tipo == "custom":
        return max(1, res.extra.get("passos", 1))
    return sum(len(g.arquivos) for g in res.grupos)


# ----------------------------------------------------------------------
# Navegadores e programas
# ----------------------------------------------------------------------

def _navegadores():
    L = P["local"]
    return [
        ("chrome", "Google Chrome", os.path.join(L, "Google", "Chrome", "User Data"), ["chrome.exe"]),
        ("edge", "Microsoft Edge", os.path.join(L, "Microsoft", "Edge", "User Data"), ["msedge.exe"]),
        ("brave", "Brave", os.path.join(L, "BraveSoftware", "Brave-Browser", "User Data"), ["brave.exe"]),
        ("vivaldi", "Vivaldi", os.path.join(L, "Vivaldi", "User Data"), ["vivaldi.exe"]),
        ("opera", "Opera", os.path.join(P["roaming"], "Opera Software", "Opera Stable"), ["opera.exe"]),
        ("operagx", "Opera GX", os.path.join(P["roaming"], "Opera Software", "Opera GX Stable"), ["opera.exe"]),
    ]


def _cache_opera(base_roaming):
    # O Opera guarda o perfil no Roaming e o cache no Local
    rel = os.path.relpath(base_roaming, P["roaming"])
    return os.path.join(P["local"], rel)


def perfis_chromium(base):
    perfis = []
    if not base or not os.path.isdir(base):
        return perfis
    if os.path.isfile(os.path.join(base, "Preferences")):
        perfis.append(base)
    try:
        for e in os.scandir(base):
            if e.is_dir(follow_symlinks=False) and (
                    e.name == "Default" or e.name.startswith("Profile ")
                    or e.name == "Guest Profile"):
                perfis.append(e.path)
    except OSError:
        pass
    return perfis


CACHES_CHROMIUM = ("Cache", "Code Cache", "GPUCache", "DawnGraphiteCache", "DawnWebGPUCache")


def alvos_chromium(bases, processos=None, programa=""):
    """Somente pastas de cache. Nunca cookies, senhas, histórico, extensões."""
    if isinstance(bases, str):
        bases = [bases]

    def gerar():
        alvos = []
        for base in bases:
            if not base or not os.path.isdir(base):
                continue
            for sub in ("ShaderCache", "GrShaderCache", "GraphiteDawnCache"):
                alvos.append(Alvo(os.path.join(base, sub), processos=processos, programa=programa))
            perfis = set(perfis_chromium(base)) | {base}
            for perfil in perfis:
                for sub in CACHES_CHROMIUM:
                    alvos.append(Alvo(os.path.join(perfil, sub), processos=processos, programa=programa))
        return alvos
    return gerar


def perfis_firefox(local=False):
    base = os.path.join(P["local"] if local else P["roaming"], "Mozilla", "Firefox", "Profiles")
    perfis = []
    try:
        for e in os.scandir(base):
            if e.is_dir(follow_symlinks=False):
                perfis.append(e.path)
    except OSError:
        pass
    return perfis


def alvos_firefox():
    alvos = []
    for p in perfis_firefox(local=True):
        alvos.append(Alvo(os.path.join(p, "cache2")))
        alvos.append(Alvo(os.path.join(p, "thumbnails")))
        alvos.append(Alvo(os.path.join(p, "startupCache")))
    return alvos


def fontes_navegador():
    """(programa, processos, tipo, pasta_do_perfil) de todos os navegadores."""
    fontes = []
    for chave, nome, base, procs in _navegadores():
        for p in perfis_chromium(base):
            fontes.append((nome, procs, "chromium", p))
    for p in perfis_firefox():
        fontes.append(("Firefox", ["firefox.exe"], "firefox", p))
    return fontes


def caminho_steam():
    if winreg:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
                v, _ = winreg.QueryValueEx(k, "SteamPath")
                if v:
                    return os.path.normpath(v)
        except OSError:
            pass
    return os.path.join(P.get("programfilesx86", ""), "Steam")


def _apps():
    """(chave, nome, processos, base_que_indica_instalado, gerador_de_alvos)"""
    L, R = P["local"], P["roaming"]
    pacotes = os.path.join(L, "Packages")
    apps = []

    def add(chave, nome, procs, base, gerador):
        apps.append((chave, nome, procs, base, gerador))

    base = os.path.join(R, "discord")
    add("discord", "Discord", ["discord.exe"], base,
        alvos_chromium(base, ["discord.exe"], "Discord"))

    base = os.path.join(L, "Spotify")
    add("spotify", "Spotify (só o cache do navegador interno, não as músicas baixadas)",
        ["spotify.exe"], base,
        alvos_chromium([os.path.join(base, "Browser"), os.path.join(R, "Spotify")],
                       ["spotify.exe"], "Spotify"))

    base = os.path.join(R, "Microsoft", "Teams")
    add("teams_classico", "Microsoft Teams (clássico)", ["teams.exe"], base,
        alvos_chromium(base, ["teams.exe"], "Teams"))

    base = os.path.join(pacotes, "MSTeams_8wekyb3d8bbwe", "LocalCache", "Microsoft", "MSTeams", "EBWebView")
    add("teams", "Microsoft Teams", ["ms-teams.exe"], base,
        alvos_chromium(base, ["ms-teams.exe"], "Teams"))

    base = os.path.join(pacotes, "5319275A.WhatsAppDesktop_cv1g1gvanyjgm", "LocalState", "EBWebView")
    add("whatsapp", "WhatsApp (só o cache, não as conversas nem as mídias)",
        ["whatsapp.exe", "whatsapp.root.exe"], base,
        alvos_chromium(base, ["whatsapp.exe", "whatsapp.root.exe"], "WhatsApp"))

    steam = caminho_steam()
    procs = ["steam.exe", "steamwebhelper.exe"]

    def steam_alvos():
        alvos = [Alvo(os.path.join(steam, "appcache", "httpcache"), processos=procs, programa="Steam")]
        alvos += alvos_chromium(os.path.join(L, "Steam", "htmlcache"), procs, "Steam")()
        return alvos
    add("steam", "Steam (cache da loja, não os jogos)", procs, os.path.join(steam, "appcache"), steam_alvos)

    base = os.path.join(R, "Zoom", "logs")
    add("zoom", "Zoom (registros antigos)", ["zoom.exe"], base,
        lambda: [Alvo(base, idade_min=UM_DIA, processos=["zoom.exe"], programa="Zoom")])

    code = os.path.join(R, "Code")

    def code_alvos():
        p = ["code.exe"]
        alvos = alvos_chromium(code, p, "VS Code")()
        alvos += [Alvo(os.path.join(code, "CachedData"), processos=p, programa="VS Code"),
                  Alvo(os.path.join(code, "CachedExtensionVSIXs"), processos=p, programa="VS Code"),
                  Alvo(os.path.join(code, "logs"), idade_min=UM_DIA, processos=p, programa="VS Code")]
        return alvos
    add("vscode", "Visual Studio Code (caches e registros)", ["code.exe"], code, code_alvos)

    base = os.path.join(L, "pip", "cache")
    add("pip", "Cache do pip (Python)", [], base, lambda: [Alvo(base)])

    base = os.path.join(L, "npm-cache")
    add("npm", "Cache do npm (Node.js)", [], base,
        lambda: [Alvo(os.path.join(base, "_cacache")), Alvo(os.path.join(base, "_logs"))])
    return apps


# ----------------------------------------------------------------------
# Categorias especiais (custom)
# ----------------------------------------------------------------------

def _integro(con):
    try:
        return con.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    except sqlite3.Error:
        return False


def _bancos_cookies(tipo, perfil):
    bancos = []
    if tipo == "chromium":
        for c in (os.path.join(perfil, "Network", "Cookies"), os.path.join(perfil, "Cookies")):
            if os.path.isfile(c):
                bancos.append((c, "cookies", "host_key"))
    else:
        c = os.path.join(perfil, "cookies.sqlite")
        if os.path.isfile(c):
            bancos.append((c, "moz_cookies", "host"))
    return bancos


def _ids_cookies(con, tabela, coluna):
    ids = []
    for rowid, host in con.execute("SELECT rowid, %s FROM %s" % (coluna, tabela)):
        if not dominio_mantido(host, MANTER_SITES):
            ids.append(rowid)
    return ids


def analisar_cookies(cat, r, em_exec, cancelado):
    bancos = []
    pulados = set()
    total = 0
    for programa, procs, tipo, perfil in fontes_navegador():
        if cancelado():
            break
        if any(p in em_exec for p in procs):
            pulados.add(programa)
            continue
        for db, tab, col in _bancos_cookies(tipo, perfil):
            try:
                con = sqlite3.connect(db, timeout=3)
                try:
                    n = len(_ids_cookies(con, tab, col))
                finally:
                    con.close()
            except sqlite3.Error:
                r.avisos.append("não foi possível ler os cookies do %s" % programa)
                continue
            if n:
                bancos.append((programa, procs, db, tab, col))
                total += n
    r.extra["bancos"] = bancos
    r.extra["passos"] = len(bancos)
    r.itens = total
    r.texto_custom = "%d cookie(s) de sites fora da lista para manter conectado" % total
    if pulados:
        r.avisos.append("pulado porque está aberto: " + ", ".join(sorted(pulados)))
    return r


def limpar_cookies(r, em_exec, cancelado, progresso):
    apagados = falhas = liberado = 0
    for programa, procs, db, tab, col in r.extra.get("bancos", []):
        if cancelado():
            break
        progresso(1)
        if any(p in em_exec for p in procs):
            falhas += 1
            continue
        try:
            antes = os.path.getsize(db)
            con = sqlite3.connect(db, timeout=3)
            try:
                if not _integro(con):
                    falhas += 1
                    continue
                ids = _ids_cookies(con, tab, col)
                with con:
                    for i in range(0, len(ids), 500):
                        parte = ids[i:i + 500]
                        con.execute("DELETE FROM %s WHERE rowid IN (%s)"
                                    % (tab, ",".join("?" * len(parte))), parte)
                con.execute("VACUUM")
                apagados += len(ids)
            finally:
                con.close()
            liberado += max(0, antes - os.path.getsize(db))
        except (sqlite3.Error, OSError):
            falhas += 1
    return apagados, falhas, liberado


HIST_CHROMIUM = ["History", "History-journal", "Visited Links", "Top Sites",
                 "Top Sites-journal", "Shortcuts", "Shortcuts-journal",
                 "Network Action Predictor", "Network Action Predictor-journal"]


def _tabelas(con):
    return {n for (n,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _sql_historico_firefox(con):
    tabelas = _tabelas(con)
    if "moz_places" not in tabelas or "moz_historyvisits" not in tabelas:
        return None
    colunas = {c[1] for c in con.execute("PRAGMA table_info(moz_places)")}
    cmds = ["DELETE FROM moz_historyvisits"]
    if "moz_inputhistory" in tabelas:
        cmds.append("DELETE FROM moz_inputhistory")
    if "foreign_count" in colunas:
        cmds.append("DELETE FROM moz_places WHERE foreign_count = 0")
    else:
        cond = []
        if "moz_bookmarks" in tabelas:
            cond.append("id NOT IN (SELECT fk FROM moz_bookmarks WHERE fk IS NOT NULL)")
        if "moz_keywords" in tabelas:
            cond.append("id NOT IN (SELECT place_id FROM moz_keywords WHERE place_id IS NOT NULL)")
        if not cond:
            return None
        cmds.append("DELETE FROM moz_places WHERE " + " AND ".join(cond))
    if "visit_count" in colunas and "last_visit_date" in colunas:
        cmds.append("UPDATE moz_places SET visit_count = 0, last_visit_date = NULL")
    if "moz_annos" in tabelas:
        cmds.append("DELETE FROM moz_annos WHERE place_id NOT IN (SELECT id FROM moz_places)")
    if "moz_places_metadata" in tabelas:
        cmds.append("DELETE FROM moz_places_metadata WHERE place_id NOT IN (SELECT id FROM moz_places)")
    if "moz_origins" in tabelas and "origin_id" in colunas:
        cmds.append("DELETE FROM moz_origins WHERE id NOT IN "
                    "(SELECT origin_id FROM moz_places WHERE origin_id IS NOT NULL)")
    return cmds


def analisar_historico(cat, r, em_exec, cancelado):
    itens = []
    pulados = set()
    total = 0
    for programa, procs, tipo, perfil in fontes_navegador():
        if cancelado():
            break
        if any(p in em_exec for p in procs):
            pulados.add(programa)
            continue
        if tipo == "chromium":
            arquivos = []
            for nome in HIST_CHROMIUM:
                c = os.path.join(perfil, nome)
                try:
                    st = os.lstat(c)
                except OSError:
                    continue
                if stat.S_ISREG(st.st_mode) and not eh_link(st):
                    arquivos.append((c, st.st_size))
            if arquivos:
                itens.append(("chromium", programa, procs, perfil, arquivos))
                total += sum(t for _, t in arquivos)
        else:
            db = os.path.join(perfil, "places.sqlite")
            if not os.path.isfile(db):
                continue
            try:
                con = sqlite3.connect(db, timeout=3)
                try:
                    n = con.execute("SELECT COUNT(*) FROM moz_historyvisits").fetchone()[0]
                finally:
                    con.close()
            except sqlite3.Error:
                r.avisos.append("não foi possível ler o histórico do Firefox")
                continue
            if n:
                itens.append(("firefox", programa, procs, perfil, [(db, 0)]))
    r.extra["itens"] = itens
    r.extra["passos"] = len(itens)
    r.itens = len(itens)
    r.total = total
    r.texto_custom = "histórico de %d perfil(is) de navegador" % len(itens)
    if total:
        r.texto_custom += ", %s" % fmt_tamanho(total)
    if pulados:
        r.avisos.append("pulado porque está aberto: " + ", ".join(sorted(pulados)))
    return r


def limpar_historico(r, em_exec, cancelado, progresso):
    apagados = falhas = liberado = 0
    for tipo, programa, procs, perfil, arquivos in r.extra.get("itens", []):
        if cancelado():
            break
        progresso(1)
        if any(p in em_exec for p in procs):
            falhas += 1
            continue
        if tipo == "chromium":
            for c, t in arquivos:
                if apagar_arquivo(c, perfil):
                    apagados += 1
                    liberado += t
                elif os.path.exists(c):
                    falhas += 1
            continue
        db = arquivos[0][0]
        try:
            antes = os.path.getsize(db)
            con = sqlite3.connect(db, timeout=3)
            try:
                if not _integro(con):
                    falhas += 1
                    continue
                cmds = _sql_historico_firefox(con)
                if not cmds:
                    falhas += 1
                    continue
                with con:                       # tudo ou nada
                    for sql in cmds:
                        con.execute(sql)
                con.execute("VACUUM")
                apagados += 1
            finally:
                con.close()
            liberado += max(0, antes - os.path.getsize(db))
        except (sqlite3.Error, OSError):
            falhas += 1
    return apagados, falhas, liberado


# --- Limpeza de Disco oficial do Windows (cleanmgr) ---------------------

VOLUME_CACHES = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches"
SAGE_NUM = 6631
SAGE_VALOR = "StateFlags%04d" % SAGE_NUM


def _handler_existe(nome):
    if not winreg:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, VOLUME_CACHES + "\\" + nome, 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY):
            return True
    except OSError:
        return False


def _limpar_marcas_cleanmgr():
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, VOLUME_CACHES, 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as raiz:
            i = 0
            nomes = []
            while True:
                try:
                    nomes.append(winreg.EnumKey(raiz, i))
                    i += 1
                except OSError:
                    break
        for n in nomes:
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, VOLUME_CACHES + "\\" + n, 0,
                                    winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY) as k:
                    winreg.DeleteValue(k, SAGE_VALOR)
            except OSError:
                pass
    except OSError:
        pass


def executar_cleanmgr(handlers):
    """Roda a Limpeza de Disco do Windows apenas com os itens pedidos.
    Só grava a marcação própria da Limpeza de Disco e apaga em seguida."""
    if not winreg:
        return False
    _limpar_marcas_cleanmgr()
    marcados = 0
    for h in handlers:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, VOLUME_CACHES + "\\" + h, 0,
                                winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY) as k:
                winreg.SetValueEx(k, SAGE_VALOR, 0, winreg.REG_DWORD, 2)
                marcados += 1
        except OSError:
            pass
    try:
        if not marcados:
            return False
        exe = os.path.join(P["system"], "cleanmgr.exe")
        r = rodar([exe, "/sagerun:%d" % SAGE_NUM], timeout=4 * UMA_HORA)
        return r.returncode == 0
    except Exception:
        return False
    finally:
        _limpar_marcas_cleanmgr()


def cat_cleanmgr(chave, nome, descricao, handlers, pastas_medir, padrao, alternativa=None):
    def analisar(cat, r, em_exec, cancelado):
        existe = pastas_medir is None
        total = 0
        negado = False
        for p in (pastas_medir() if pastas_medir else []):
            if p and os.path.isdir(p):
                existe = True
                t, n = dir_tamanho(p, cancelado)
                total += t
                negado = negado or n
        disponivel = any(_handler_existe(h) for h in handlers) or alternativa is not None
        if not existe or not disponivel:
            r.itens = 0
            r.texto_custom = "nada para limpar"
            return r
        r.itens = 1
        r.total = total
        if total:
            r.texto_custom = "%s%s (o espaço real liberado é medido no final)" % (
                "pelo menos " if negado else "cerca de ", fmt_tamanho(total))
        else:
            r.texto_custom = "tamanho não pode ser medido antes; é medido no final"
        return r

    def limpar(r, em_exec, cancelado, progresso):
        antes = espaco_livre()
        ok = executar_cleanmgr(handlers)
        if not ok and alternativa:
            ok = alternativa()
        depois = espaco_livre()
        progresso(1)
        return (1 if ok else 0), (0 if ok else 1), max(0, depois - antes)

    return Categoria(chave, "Windows avançado", nome, descricao, padrao=padrao, admin=True,
                     tipo="custom", f_analisar=analisar, f_limpar=limpar, demorado=True)


# ----------------------------------------------------------------------
# Criptografia do disco: BitLocker (ferramenta, nao e limpeza)
# Usa a interface oficial do Windows (WMI, classe Win32_EncryptableVolume),
# que responde com numeros e por isso funciona em qualquer idioma.
# O LS Cleaner le a situacao, desliga e salva a chave. Para LIGAR, so abre a
# tela do Windows, que cuida de guardar a chave de recuperacao.
# A chave nunca vai para o registro de limpezas.
# ----------------------------------------------------------------------

_PS_BDE = ("$ErrorActionPreference='Stop'; "
           "$vs = Get-CimInstance -Namespace 'root/CIMV2/Security/MicrosoftVolumeEncryption' "
           "-ClassName Win32_EncryptableVolume; ")

_PS_BDE_LISTA = _PS_BDE + (
    "foreach ($v in $vs) { if ($v.DriveLetter) { "
    "$t = Invoke-CimMethod -InputObject $v -MethodName GetLockStatus; "
    "$c = Invoke-CimMethod -InputObject $v -MethodName GetConversionStatus "
    "-Arguments @{PrecisionFactor=[uint32]0}; "
    "$p = Invoke-CimMethod -InputObject $v -MethodName GetProtectionStatus; "
    "'LSV|{0}|{1}|{2}|{3}|{4}|{5}' -f $v.DriveLetter, $t.LockStatus, $c.ReturnValue, "
    "$c.ConversionStatus, $c.EncryptionPercentage, $p.ProtectionStatus } }; 'LSFIM'")

_PS_BDE_DESLIGAR = _PS_BDE + (
    "$v = $vs | Where-Object { $_.DriveLetter -eq '%s' }; "
    "$r = Invoke-CimMethod -InputObject $v -MethodName Decrypt; "
    "'LSR|{0}' -f $r.ReturnValue")

_PS_BDE_CHAVE = _PS_BDE + (
    "$v = $vs | Where-Object { $_.DriveLetter -eq '%s' }; "
    "$k = Invoke-CimMethod -InputObject $v -MethodName GetKeyProtectors "
    "-Arguments @{KeyProtectorType=[uint32]3}; "
    "foreach ($id in $k.VolumeKeyProtectorID) { "
    "$n = Invoke-CimMethod -InputObject $v -MethodName GetKeyProtectorNumericalPassword "
    "-Arguments @{VolumeKeyProtectorID=$id}; "
    "'LSK|{0}|{1}' -f $id, $n.NumericalPassword }; 'LSFIM'")


def _powershell(script, timeout=180):
    exe = os.path.join(P["system"], "WindowsPowerShell", "v1.0", "powershell.exe")
    r = rodar([exe, "-NoProfile", "-NonInteractive", "-Command", script], timeout=timeout)
    return (r.stdout.decode("ascii", errors="ignore"),
            r.stderr.decode(_oem(), errors="ignore"))


class UnidadeBitLocker:
    """Situacao de uma unidade. situacao: 'off', 'on', 'sem_protecao', 'ligando',
    'desligando', 'ligando_pausa', 'desligando_pausa', 'trancada' ou 'erro'."""

    def __init__(self, letra, situacao, porcento=0):
        self.letra = letra
        self.situacao = situacao
        self.porcento = porcento      # quanto do disco esta criptografado
        self.sistema = letra.upper() == str(P.get("drive_sistema", ""))[:2].upper()

    def pode_desligar(self):
        return self.situacao in ("on", "sem_protecao", "ligando", "ligando_pausa",
                                 "desligando_pausa")

    def pode_ligar(self):
        return self.situacao in ("off", "sem_protecao")

    def pode_salvar_chave(self):
        return self.situacao in ("on", "sem_protecao", "ligando", "ligando_pausa")

    def criptografada(self):
        return self.situacao not in ("off", "erro")

    def texto(self):
        nome = "Unidade %s%s" % (self.letra[0], " (Windows)" if self.sistema else "")
        frases = {
            "off": "criptografia desligada",
            "on": "criptografia ligada",
            "sem_protecao": "disco criptografado, mas com a proteção suspensa ou ainda não ativada",
            "ligando": "criptografando, %d%% pronto" % self.porcento,
            "desligando": "desligando a criptografia, %d%% pronto" % (100 - self.porcento),
            "ligando_pausa": "criptografia em pausa, %d%% pronto" % self.porcento,
            "desligando_pausa": "desligamento em pausa, %d%% pronto" % (100 - self.porcento),
            "trancada": "trancada; abra a unidade no Explorador de Arquivos com a senha ou a chave",
            "erro": "não foi possível ler a situação",
        }
        return "%s: %s" % (nome, frases[self.situacao])


def _ler_unidades_bitlocker(texto):
    unidades = []
    for linha in texto.splitlines():
        partes = linha.strip().split("|")
        if partes[0] != "LSV" or len(partes) != 7:
            continue
        letra = partes[1].upper()
        if not re.match(r"^[A-Z]:$", letra):
            continue

        def num(v):
            return int(v) if v.isdigit() else None
        tranca, codigo, conv, pct, prot = [num(v) for v in partes[2:]]
        if tranca == 1:
            sit = "trancada"
        elif codigo != 0 or conv is None:
            sit = "erro"
        elif conv == 1:
            sit = "on" if prot == 1 else "sem_protecao"
        else:
            sit = {0: "off", 2: "ligando", 3: "desligando", 4: "ligando_pausa",
                   5: "desligando_pausa"}.get(conv, "erro")
        unidades.append(UnidadeBitLocker(letra, sit, pct or 0))
    unidades.sort(key=lambda u: (not u.sistema, u.letra))
    return unidades


def estado_bitlocker():
    """Retorna (estado, unidades, detalhe). estado: 'ok', 'sem_admin', 'sem_suporte' ou
    'erro'. So le, nao muda nada."""
    if not ADMIN:
        return "sem_admin", [], ""
    try:
        saida, erro = _powershell(_PS_BDE_LISTA)
    except Exception as e:
        return "erro", [], str(e)
    unidades = _ler_unidades_bitlocker(saida)
    if unidades:
        return "ok", unidades, ""
    if "LSFIM" in saida or "0x8004100e" in erro.lower() or "0x80041010" in erro.lower():
        return "sem_suporte", [], ""
    return "erro", [], " ".join(erro.split())[:300]


def texto_estado_bitlocker(estado, detalhe=""):
    if estado == "sem_admin":
        return ("Não dá para ver nem alterar sem o modo administrador. Reinicie o LS Cleaner "
                "como administrador.")
    if estado == "sem_suporte":
        return "Este computador não tem unidades que possam usar o BitLocker."
    return ("Não foi possível ler a situação. %s" % detalhe).strip()


def desligar_bitlocker(letra):
    """Manda o Windows descriptografar a unidade. Retorna (ok, mensagem). O comando
    volta na hora; o Windows continua o trabalho sozinho."""
    if not re.match(r"^[A-Z]:$", letra):
        return False, "Unidade inválida."
    try:
        saida, erro = _powershell(_PS_BDE_DESLIGAR % letra)
    except Exception as e:
        return False, str(e)
    mt = re.search(r"LSR\|(\d+)", saida)
    if not mt:
        return False, " ".join(erro.split())[:300]
    codigo = int(mt.group(1))
    if codigo == 0:
        return True, ""
    if codigo == 0x80310000:
        return False, ("A unidade está trancada. Abra ela no Explorador de Arquivos com a "
                       "senha ou a chave de recuperação e tente de novo.")
    if codigo == 0x80310029:
        return False, ("Esta unidade guarda as chaves que abrem outras unidades "
                       "automaticamente. Desligue primeiro a criptografia das outras "
                       "unidades e, quando terminar, desligue a desta.")
    return False, "O Windows recusou o pedido (código 0x%08X)." % codigo


def chaves_bitlocker(letra):
    """Retorna (lista de (identificacao, chave de 48 numeros), mensagem de erro)."""
    if not re.match(r"^[A-Z]:$", letra):
        return [], "Unidade inválida."
    try:
        saida, erro = _powershell(_PS_BDE_CHAVE % letra)
    except Exception as e:
        return [], str(e)
    chaves = re.findall(r"LSK\|(\{[0-9A-Fa-f-]+\})\|(\d{6}(?:-\d{6}){7})", saida)
    if not chaves and "LSFIM" not in saida:
        return [], " ".join(erro.split())[:300] or "O Windows não respondeu."
    return chaves, ""


def texto_arquivo_chave(letra, chaves, computador, quando):
    linhas = ["CHAVE DE RECUPERAÇÃO DO BITLOCKER", "",
              "Computador: %s" % computador,
              "Unidade: %s" % letra,
              "Salva em: %s" % quando, ""]
    for i, (ident, chave) in enumerate(chaves, 1):
        if len(chaves) > 1:
            linhas.append("CHAVE %d DE %d" % (i, len(chaves)))
        linhas += ["Identificação: %s" % ident.strip("{}"),
                   "Chave de recuperação: %s" % chave, "",
                   "A mesma chave, em grupos, para ditar ou digitar:"]
        linhas += ["Grupo %d: %s" % (n, g) for n, g in enumerate(chave.split("-"), 1)]
        linhas.append("")
    linhas += ["COMO USAR",
               "Se o computador ligar numa tela pedindo a chave de recuperação, compare a",
               "identificação que aparece na tela com a deste arquivo e digite os 48 números.",
               "", "CUIDADOS",
               "- Guarde uma cópia fora deste computador: em um pen drive ou impressa.",
               "- Quem tiver esta chave consegue abrir o disco. Não mostre para ninguém em",
               "  quem você não confia.",
               "- Se você desligar a criptografia e ligar de novo, a chave muda. Salve a nova."]
    return "\r\n".join(linhas) + "\r\n"


def salvar_chave_bitlocker(caminho, texto):
    """Grava e confere lendo de volta. Levanta OSError se algo der errado."""
    with open(caminho, "w", encoding="utf-8-sig", newline="") as f:
        f.write(texto)
        f.flush()
        os.fsync(f.fileno())
    with open(caminho, encoding="utf-8-sig", newline="") as f:
        if f.read() != texto:
            raise OSError("o arquivo gravado não confere")


def abrir_tela_bitlocker():
    """Abre a tela oficial do Windows para ligar a criptografia. Retorna True se abriu."""
    edicao = ""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SOFTWARE\Microsoft\Windows NT\CurrentVersion", 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            edicao = str(winreg.QueryValueEx(k, "EditionID")[0])
    except Exception:
        pass
    try:
        if edicao.lower().startswith("core"):      # Windows Home
            os.startfile("ms-settings:deviceencryption")
        else:
            subprocess.Popen([os.path.join(P["system"], "control.exe"), "/name",
                              "Microsoft.BitLockerDriveEncryption"])
        return True
    except Exception:
        return False


def _oem():
    try:
        return "cp%d" % ctypes.windll.kernel32.GetOEMCP()
    except Exception:
        return "cp850"


def alvos_apps_store():
    """So as pastas temporarias e de cache de navegador de cada app da Loja."""
    alvos = []
    base = os.path.join(P["local"], "Packages")
    try:
        for e in os.scandir(base):
            if e.is_dir(follow_symlinks=False):
                for sub in (("AC", "Temp"), ("AC", "INetCache")):
                    alvos.append(Alvo(os.path.join(e.path, *sub), idade_min=UM_DIA))
    except OSError:
        pass
    return alvos


def _delivery_powershell():
    try:
        r = rodar(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                   "Delete-DeliveryOptimizationCache -Force"], timeout=UMA_HORA)
        return r.returncode == 0
    except Exception:
        return False


def _analisar_dism(cat, r, em_exec, cancelado):
    r.itens = 1
    r.texto_custom = ("pronto para executar; o espaço liberado é medido no final "
                      "(pode demorar de 5 a 30 minutos)")
    return r


def _limpar_dism(r, em_exec, cancelado, progresso):
    """Roda o DISM e repassa a porcentagem que ele informa."""
    antes = espaco_livre()
    ok = False
    try:
        dism = os.path.join(P["system"], "Dism.exe")
        proc = subprocess.Popen([dism, "/Online", "/Cleanup-Image", "/StartComponentCleanup",
                                 "/NoRestart"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                creationflags=CREATE_NO_WINDOW)
        buf = b""
        ultimo = None
        while True:
            ch = proc.stdout.read(1)
            if not ch:
                break
            if ch in (b"\r", b"\n", b"]"):
                linha = buf.decode("cp850", errors="ignore")
                buf = b""
                mt = re.search(r"(\d{1,3})[.,]\d+\s*%", linha)
                if mt and mt.group(1) != ultimo:
                    ultimo = mt.group(1)
                    andamento("%s por cento" % ultimo)
            else:
                buf = (buf + ch)[-200:]
        proc.wait()
        ok = proc.returncode in (0, 3010)
    except Exception:
        ok = False
    andamento(None)
    depois = espaco_livre()
    progresso(1)
    return (1 if ok else 0), (0 if ok else 1), max(0, depois - antes)


# ----------------------------------------------------------------------
# Cache de DNS e area de transferencia (itens da limpeza)
# ----------------------------------------------------------------------

def _analisar_dns(cat, r, em_exec, cancelado):
    r.itens = 1
    r.total = 0
    r.texto_custom = "pronto para limpar (não libera espaço; ajuda quando um site não abre)"
    return r


def _limpar_dns(r, em_exec, cancelado, progresso):
    r.cat.ultima_linha = None
    try:
        ok = rodar(["ipconfig", "/flushdns"], timeout=120).returncode == 0
    except Exception:
        ok = False
    progresso(1)
    r.cat.ultima_linha = "limpo" if ok else "não foi possível limpar"
    return (1 if ok else 0), (0 if ok else 1), 0


def historico_area_ligado():
    """Le (sem alterar) se o historico da area de transferencia (Windows+V) esta ligado."""
    if not winreg:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Clipboard") as k:
            return winreg.QueryValueEx(k, "EnableClipboardHistory")[0] == 1
    except OSError:
        return False


def _area_tem_conteudo():
    try:
        return ctypes.windll.user32.CountClipboardFormats() > 0
    except Exception:
        return False


def _esvaziar_area_atual():
    u = ctypes.windll.user32
    for _ in range(10):
        if u.OpenClipboard(None):
            try:
                return bool(u.EmptyClipboard())
            finally:
                u.CloseClipboard()
        time.sleep(0.2)
    return False


_PS_HISTORICO = (
    "$null = [Windows.ApplicationModel.DataTransfer.Clipboard, "
    "Windows.ApplicationModel.DataTransfer, ContentType=WindowsRuntime]; "
    "if ([Windows.ApplicationModel.DataTransfer.Clipboard]::ClearHistory()) "
    "{ 'LS_OK' } else { 'LS_FALHA' }")


def _limpar_historico_area():
    """Usa a funcao oficial do Windows (a mesma do botao Limpar das Configuracoes).
    Os itens fixados no historico sao mantidos."""
    try:
        r = rodar(["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS_HISTORICO],
                  timeout=120)
        return b"LS_OK" in r.stdout
    except Exception:
        return False


def _analisar_area(cat, r, em_exec, cancelado):
    tem = _area_tem_conteudo()
    hist = historico_area_ligado()
    if not tem and not hist:
        r.itens = 0
        r.texto_custom = "vazia"
        return r
    r.itens = 1
    r.total = 0
    partes = []
    if tem:
        partes.append("o que está copiado agora")
    if hist:
        partes.append("o histórico do Windows+V, mantendo os itens fixados")
    r.texto_custom = "pronta para limpar: " + " e ".join(partes)
    return r


def _limpar_area(r, em_exec, cancelado, progresso):
    r.cat.ultima_linha = None
    atual = _esvaziar_area_atual()
    hist = None
    if historico_area_ligado():
        hist = _limpar_historico_area()
    progresso(1)
    if hist is False:
        r.cat.ultima_linha = (("conteúdo atual limpo, " if atual else "")
                              + "mas o histórico do Windows+V não pôde ser limpo; limpe pelas "
                              "Configurações do Windows, em Sistema, Área de transferência")
        return (1 if atual else 0), 1, 0
    if not atual and hist is None:
        r.cat.ultima_linha = "não foi possível limpar (outro programa estava usando)"
        return 0, 1, 0
    r.cat.ultima_linha = ("limpa, inclusive o histórico; os itens fixados foram mantidos"
                          if hist else "limpa")
    return 1, 0, 0


# ----------------------------------------------------------------------
# Historico do Executar (Windows+R) e "mais usados" do Iniciar (ferramenta)
# Mexe em UM unico valor do registro do usuario: Start_TrackProgs, o mesmo
# que o botao "Melhorar o Iniciar e os resultados da pesquisa" das
# Configuracoes altera. Nada mais e tocado.
# ----------------------------------------------------------------------

CHAVE_AVANCADO = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"
CHAVE_RUNMRU = r"Software\Microsoft\Windows\CurrentVersion\Explorer\RunMRU"


def _ler_dword(raiz, chave, nome):
    try:
        with winreg.OpenKey(raiz, chave) as k:
            return winreg.QueryValueEx(k, nome)[0]
    except OSError:
        return None


def rastreamento_bloqueado():
    """True quando uma politica (da empresa ou do administrador) desliga o recurso."""
    for raiz in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        if _ler_dword(raiz, r"Software\Policies\Microsoft\Windows\EdgeUI",
                      "DisableMFUTracking") == 1:
            return True
    return False


def estado_rastreamento():
    """'on', 'off' ou 'bloqueado'. So le."""
    if not winreg:
        return "on"
    if rastreamento_bloqueado():
        return "bloqueado"
    v = _ler_dword(winreg.HKEY_CURRENT_USER, CHAVE_AVANCADO, "Start_TrackProgs")
    return "off" if v == 0 else "on"


def comandos_executar():
    """Quantos comandos o historico do Executar guarda agora. So le."""
    if not winreg:
        return 0
    n = 0
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, CHAVE_RUNMRU) as k:
            i = 0
            while True:
                try:
                    nome = winreg.EnumValue(k, i)[0]
                except OSError:
                    break
                if len(nome) == 1 and nome.isalpha():
                    n += 1
                i += 1
    except OSError:
        pass
    return n


def texto_estado_rastreamento(estado):
    n = comandos_executar()
    if estado == "bloqueado":
        return ("O histórico está desligado por uma regra da organização ou do administrador "
                "do computador. O LS Cleaner não mexe nisso.")
    if estado == "off":
        t = "Histórico desligado: o Windows não guarda os comandos do Executar."
        if n:
            t += (" A lista antiga ainda tem %d comando(s). Se ela continuar aparecendo no "
                  "Executar, saia do Windows e entre de novo." % n)
        return t
    return ("Histórico ligado: o Windows guarda os comandos do Executar%s e mostra os "
            "aplicativos mais usados no Iniciar." % (" (%d guardado(s) agora)" % n if n else ""))


def _avisar_windows_mudanca():
    """Avisa o Windows e o Explorador que a configuracao mudou (como faz o painel)."""
    try:
        resultado = ctypes.c_size_t()
        ctypes.windll.user32.SendMessageTimeoutW(
            0xFFFF, 0x001A, 0, "TraySettings", 0x0002, 3000, ctypes.byref(resultado))
    except Exception:
        pass


def definir_rastreamento(ligar):
    """Muda so o valor Start_TrackProgs do usuario. Retorna (ok, mensagem)."""
    if rastreamento_bloqueado():
        return False, texto_estado_rastreamento("bloqueado")
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, CHAVE_AVANCADO, 0,
                                winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "Start_TrackProgs", 0, winreg.REG_DWORD, 1 if ligar else 0)
    except OSError as e:
        return False, str(e)
    _avisar_windows_mudanca()
    return True, ""


# ----------------------------------------------------------------------
# Armazenamento reservado (ferramenta, nao e limpeza)
# ----------------------------------------------------------------------

def _dism_reservado(*args):
    dism = os.path.join(P["system"], "Dism.exe")
    r = rodar([dism, "/English", "/Online"] + list(args), timeout=900)
    return r.returncode, (r.stdout + r.stderr).decode(_oem(), errors="ignore")


def _sem_suporte(texto):
    b = texto.lower()
    return ("is unknown" in b or "not recognized" in b or "error: 87" in b
            or "not supported on this" in b)


def estado_armazenamento_reservado():
    """Retorna (estado, detalhe). estado: 'on', 'off', 'sem_admin', 'sem_suporte' ou
    'erro'. Só lê, não muda nada."""
    if not ADMIN:
        return "sem_admin", ""
    try:
        cod, texto = _dism_reservado("/Get-ReservedStorageState")
    except Exception as e:
        return "erro", str(e)
    mt = re.search(r"reserved storage[^\n]*?\b(disabled|enabled)\b", texto, re.I)
    if mt:
        return ("off" if mt.group(1).lower() == "disabled" else "on"), ""
    if _sem_suporte(texto):
        return "sem_suporte", ""
    return "erro", texto.strip()[-300:]


def texto_estado_reservado(estado, detalhe=""):
    if estado == "on":
        return ("Armazenamento reservado ligado. O Windows está guardando uma parte do disco "
                "só para as atualizações.")
    if estado == "off":
        return ("Armazenamento reservado desligado. As atualizações usam o espaço livre "
                "normal do disco.")
    if estado == "sem_admin":
        return ("Não dá para ver nem alterar sem o modo administrador. Reinicie o LS Cleaner "
                "como administrador.")
    if estado == "sem_suporte":
        return ("Esta versão do Windows não tem armazenamento reservado. Ele existe a partir "
                "do Windows 10 versão 2004.")
    return "Não foi possível ler a situação. %s" % detalhe


def definir_armazenamento_reservado(ligar):
    """Retorna (ok, mensagem)."""
    try:
        cod, texto = _dism_reservado("/Set-ReservedStorageState",
                                     "/State:" + ("Enabled" if ligar else "Disabled"))
    except Exception as e:
        return False, str(e)
    if cod in (0, 3010):
        return True, ""
    b = texto.lower()
    if "in use" in b or "servicing operation" in b:
        return False, ("O Windows está usando o armazenamento reservado agora, "
                       "provavelmente instalando uma atualização. Espere a atualização "
                       "terminar (às vezes é preciso reiniciar o computador) e tente de novo.")
    if _sem_suporte(texto):
        return False, texto_estado_reservado("sem_suporte")
    return False, texto.strip()[-300:]


# ----------------------------------------------------------------------
# Hibernacao (ferramenta, nao e limpeza)
# ----------------------------------------------------------------------

def tamanho_hiberfil():
    """Tamanho do hiberfil.sys, ou None se nao existir."""
    try:
        with os.scandir(P["drive_sistema"]) as it:
            for e in it:
                if e.name.lower() == "hiberfil.sys":
                    try:
                        return e.stat(follow_symlinks=False).st_size
                    except OSError:
                        return 0
    except OSError:
        pass
    return None


def memoria_ram():
    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
    try:
        st = MEMORYSTATUSEX()
        st.dwLength = ctypes.sizeof(st)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            return int(st.ullTotalPhys)
    except Exception:
        pass
    return 0


def estado_hibernacao():
    """Retorna (estado, tamanho). estado: 'off', 'reduced', 'full' ou 'on'
    ('on' = ligada, mas sem dar para saber o tipo). So leitura."""
    tam = tamanho_hiberfil()
    habilitada = None
    if winreg:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Power",
                                0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
                habilitada = winreg.QueryValueEx(k, "HibernateEnabled")[0]
        except OSError:
            pass
    if habilitada == 0 or (tam is None and habilitada != 1):
        return "off", None
    ram = memoria_ram()
    if tam and ram:
        # arquivo completo: cerca de 40% da RAM; reduzido: cerca de 20%
        return ("reduced" if tam < ram * 0.3 else "full"), tam
    return "on", tam


def texto_estado_hibernacao(estado, tam):
    if estado == "off":
        return "Hibernação desligada. Não existe arquivo de hibernação."
    t = (", arquivo com %s" % fmt_tamanho(tam)) if tam else ""
    if estado == "reduced":
        return "Hibernação no modo reduzido%s. A Inicialização Rápida funciona; a opção Hibernar não." % t
    if estado == "full":
        return "Hibernação ligada no modo completo%s." % t
    return "Hibernação ligada%s." % t


def powercfg_hibernacao(modo):
    """modo: 'off', 'reduced' ou 'full'. Retorna (ok, mensagem)."""
    if modo == "off":
        cmds = [["powercfg", "/hibernate", "off"]]
    elif modo == "reduced":
        cmds = [["powercfg", "/hibernate", "on"], ["powercfg", "/hibernate", "/type", "reduced"]]
    else:
        cmds = [["powercfg", "/hibernate", "on"], ["powercfg", "/hibernate", "/type", "full"]]
    for c in cmds:
        try:
            r = rodar(c, timeout=120)
        except Exception as e:
            return False, str(e)
        if r.returncode != 0:
            return False, (r.stdout + r.stderr).decode(_oem(), errors="ignore").strip()
    return True, ""


# ----------------------------------------------------------------------
# Catalogo de categorias
# ----------------------------------------------------------------------

def _existe(*partes):
    caminho = os.path.join(*partes)
    return caminho if os.path.isdir(caminho) else ""


def montar_categorias():
    L, W, PD = P["local"], P["windows"], P["programdata"]
    D = P["drive_sistema"]
    S = "Sistema"
    cats = [
        Categoria("temp_usuario", S, "Arquivos temporários do usuário",
                  "Arquivos que os programas deixam na pasta Temp. Só são apagados os que têm "
                  "mais de 1 dia, para não atrapalhar instalações em andamento. Arquivos em uso "
                  "são pulados.",
                  lambda: [Alvo(P["temp"], idade_min=UM_DIA)]),
        Categoria("temp_windows", S, "Arquivos temporários do Windows",
                  "Pasta Temp do próprio Windows. Só arquivos com mais de 1 dia. "
                  "Precisa do modo administrador.",
                  lambda: [Alvo(os.path.join(W, "Temp"), idade_min=UM_DIA)], admin=True),
        Categoria("lixeira", S, "Lixeira",
                  "Esvazia a Lixeira de todos os discos. Depois disso os arquivos não podem "
                  "ser recuperados pela Lixeira.", tipo="lixeira"),
        Categoria("miniaturas", S, "Cache de miniaturas",
                  "Imagens pequenas que o Explorador guarda para mostrar fotos e vídeos. "
                  "O Windows recria sozinho quando precisar.",
                  lambda: [Alvo(os.path.join(L, "Microsoft", "Windows", "Explorer"),
                                padroes=["thumbcache_*.db"], recursivo=False)]),
        Categoria("erros_windows", S, "Relatórios de erro do Windows",
                  "Relatórios gerados quando um programa trava. Só servem para enviar a "
                  "Microsoft. A parte do sistema precisa do modo administrador.",
                  lambda: [Alvo(os.path.join(L, "Microsoft", "Windows", "WER")),
                           Alvo(os.path.join(PD, "Microsoft", "Windows", "WER"), admin=True)]),
        Categoria("despejos", S, "Despejos de memória de travamentos",
                  "Arquivos de despejo (dumps) criados quando um programa ou o próprio Windows "
                  "trava, incluindo o MEMORY.DMP, que pode ter o tamanho da memória RAM. "
                  "A parte do sistema precisa do modo administrador.",
                  lambda: [Alvo(os.path.join(L, "CrashDumps")),
                           Alvo(os.path.join(W, "Minidump"), admin=True),
                           Alvo(W, exatos=["MEMORY.DMP"], admin=True)]),
        Categoria("directx", S, "Cache de sombreadores do DirectX e da placa de vídeo",
                  "Arquivos que os jogos e a placa de vídeo guardam para carregar mais rápido. "
                  "São recriados automaticamente.",
                  lambda: [Alvo(p) for p in (
                      _existe(L, "D3DSCache"), _existe(L, "NVIDIA", "DXCache"),
                      _existe(L, "NVIDIA", "GLCache"), _existe(L, "AMD", "DxCache"),
                      _existe(L, "AMD", "GLCache")) if p]),
        Categoria("inetcache", S, "Arquivos de internet temporários do Windows",
                  "Cache de páginas usado pelo próprio Windows, pela Ajuda e por programas "
                  "antigos que usam o mecanismo do Internet Explorer. Não afeta os navegadores "
                  "nem o seu login nos sites.",
                  lambda: [Alvo(os.path.join(L, "Microsoft", "Windows", "INetCache"))]),
        Categoria("apps_store", S, "Cache dos aplicativos da Microsoft Store",
                  "Apaga só as pastas temporárias e de cache de cada aplicativo da Loja "
                  "(arquivos com mais de 1 dia). Nenhum dado, configuração ou login dos "
                  "aplicativos é apagado.",
                  alvos_apps_store),
        Categoria("logs_windows", S, "Registros (logs) antigos do Windows",
                  "Arquivos de registro do Windows com mais de 7 dias, na pasta Windows\\Logs. "
                  "Os registros em uso são pulados. Precisa do modo administrador.",
                  lambda: [Alvo(os.path.join(W, "Logs"),
                                padroes=["*.log", "*.etl", "cbspersist_*.cab", "*.lo_"],
                                idade_min=SETE_DIAS)], admin=True),
        Categoria("dns", S, "Cache de DNS",
                  "Esvazia a lista de endereços de sites que o Windows guarda, usando o "
                  "comando oficial (ipconfig /flushdns). Não libera espaço, mas resolve sites "
                  "que não abrem ou abrem o servidor antigo depois de uma mudança de "
                  "hospedagem ou de provedor. Não faz mal nenhum: o Windows monta a lista de "
                  "novo sozinho.",
                  tipo="custom", f_analisar=_analisar_dns, f_limpar=_limpar_dns),
    ]

    for chave, nome, base, procs in _navegadores():
        if os.path.isdir(base):
            bases = [base]
            if chave.startswith("opera"):
                bases.append(_cache_opera(base))
            cats.append(Categoria(
                "cache_" + chave, "Navegador", "Cache do " + nome,
                "Apaga somente o cache (cópias temporárias de páginas e imagens). NÃO apaga "
                "senhas, cookies, histórico, favoritos nem extensões; você continua logado "
                "nos sites. O navegador precisa estar fechado.",
                alvos_chromium(bases), processos=procs, programa=nome))
    if perfis_firefox(local=True):
        cats.append(Categoria(
            "cache_firefox", "Navegador", "Cache do Mozilla Firefox",
            "Apaga somente o cache do Firefox. NÃO apaga senhas, cookies, histórico nem "
            "favoritos. O Firefox precisa estar fechado.",
            alvos_firefox, processos=["firefox.exe"], programa="Firefox"))

    for chave, nome, procs, base, gerador in _apps():
        if base and os.path.isdir(base):
            cats.append(Categoria(
                "app_" + chave, "Programa", nome,
                "Apaga apenas arquivos de cache e registros temporários deste programa. "
                "Nenhuma configuração, conta, conversa ou arquivo seu é apagado. "
                + ("O programa precisa estar fechado." if procs else ""),
                gerador, processos=procs, programa=nome.split(" (")[0]))

    cats += [
        Categoria("cookies", "Privacidade", "Cookies dos navegadores",
                  "Apaga os cookies de todos os navegadores, MENOS os dos sites da lista "
                  "'Sites para manter conectado' (menu Ferramentas). Nos demais sites você "
                  "será desconectado. Senhas salvas NÃO são apagadas. Os navegadores precisam "
                  "estar fechados. Vem desmarcado por padrão.",
                  tipo="custom", f_analisar=analisar_cookies, f_limpar=limpar_cookies,
                  padrao=False),
        Categoria("historico", "Privacidade", "Histórico dos navegadores",
                  "Apaga o histórico de páginas visitadas e a lista de downloads de todos os "
                  "navegadores (os arquivos baixados continuam no lugar). Favoritos, senhas e "
                  "cookies NÃO são apagados. Os navegadores precisam estar fechados. Vem "
                  "desmarcado por padrão.",
                  tipo="custom", f_analisar=analisar_historico, f_limpar=limpar_historico,
                  padrao=False),
        Categoria("recentes", "Privacidade", "Lista de arquivos recentes",
                  "Apaga apenas os atalhos da lista de itens recentes do Windows. Os arquivos "
                  "de verdade NÃO são apagados. Vem desmarcado por padrão.",
                  lambda: [Alvo(P["recentes"], padroes=["*.lnk"], recursivo=False,
                                apagar_pastas_vazias=False)], padrao=False),
        Categoria("area_transferencia", "Privacidade", "Área de transferência",
                  "Limpa o que está copiado agora (Control+C) e, se o histórico da área de "
                  "transferência estiver ligado, também o histórico do Windows+V, usando a "
                  "função oficial do Windows. Os itens que você fixou no histórico são "
                  "mantidos. ATENÇÃO: se você copiou alguma coisa para colar depois, ela será "
                  "perdida. Vem desmarcado por padrão.",
                  tipo="custom", f_analisar=_analisar_area, f_limpar=_limpar_area,
                  padrao=False),

        cat_cleanmgr(
            "otimizacao_entrega", "Cache da Otimização de Entrega",
            "Cópias de atualizações que o Windows guarda para compartilhar com outros "
            "computadores. Pode ocupar vários gigas. A limpeza é feita pela Limpeza de Disco "
            "oficial do Windows. Precisa do modo administrador.",
            ["Delivery Optimization Files"],
            lambda: [os.path.join(W, "ServiceProfiles", "NetworkService", "AppData", "Local",
                                  "Microsoft", "Windows", "DeliveryOptimization", "Cache"),
                     os.path.join(W, "SoftwareDistribution", "DeliveryOptimization")],
            padrao=True, alternativa=_delivery_powershell),
        cat_cleanmgr(
            "instalacao_windows", "Arquivos de instalação e atualização do Windows",
            "Arquivos temporários e registros deixados por grandes atualizações do Windows "
            "(pastas $WINDOWS.~BT e $WINDOWS.~WS). A limpeza é feita pela Limpeza de Disco "
            "oficial do Windows. Precisa do modo administrador.",
            ["Temporary Setup Files", "Windows Upgrade Log Files", "Setup Log Files"],
            lambda: [os.path.join(D, "$WINDOWS.~BT"), os.path.join(D, "$WINDOWS.~WS")],
            padrao=True),
        Categoria("windows_update", "Windows avançado", "Arquivos baixados pelo Windows Update",
                  "Atualizações já baixadas que ficam guardadas. Se o Windows precisar, baixa de "
                  "novo. O serviço do Windows Update é parado durante a limpeza e religado "
                  "depois. Precisa do modo administrador. Vem desmarcado por padrão.",
                  lambda: [Alvo(os.path.join(W, "SoftwareDistribution", "Download"))],
                  padrao=False, admin=True, servicos=["wuauserv", "bits"]),
        Categoria("componentes", "Windows avançado", "Limpeza de componentes do Windows (DISM)",
                  "Remove versões antigas de componentes que ficaram depois das atualizações, "
                  "usando a ferramenta oficial DISM. As atualizações instaladas continuam podendo "
                  "ser desinstaladas. Costuma liberar bastante espaço, mas pode demorar de 5 a 30 "
                  "minutos. Precisa do modo administrador. Vem desmarcado por padrão.",
                  tipo="custom", f_analisar=_analisar_dism, f_limpar=_limpar_dism,
                  padrao=False, admin=True, demorado=True),
        cat_cleanmgr(
            "restos_windows", "Restos diversos do Windows",
            "Itens menores da Limpeza de Disco oficial do Windows: restos do verificador de "
            "disco (ChkDsk), arquivos de log do Microsoft Defender, arquivos do Hub de "
            "Comentários, conteúdo da demonstração de loja e programas baixados antigos do "
            "Internet Explorer. Precisa do modo administrador.",
            ["Old ChkDsk Files", "Windows Defender", "Feedback Hub Archive log files",
             "RetailDemo Offline Content", "Downloaded Program Files"],
            None, padrao=True),
        cat_cleanmgr(
            "drivers_antigos", "Pacotes de drivers antigos",
            "Versões antigas de drivers que o Windows guarda depois de atualizá-los. Pode "
            "ocupar alguns gigas. Os drivers em uso não são tocados. ATENÇÃO: depois de "
            "limpar, não dá para voltar um driver para a versão anterior. Feito pela "
            "Limpeza de Disco oficial do Windows. Precisa do modo administrador. Vem "
            "desmarcado por padrão.",
            ["Device Driver Packages"], None, padrao=False),
        cat_cleanmgr(
            "windows_old", "Instalação anterior do Windows (Windows.old)",
            "A cópia da versão anterior do Windows, guardada depois de uma grande "
            "atualização. Pode ter mais de 20 gigas. ATENÇÃO: depois de apagar, não será mais "
            "possível voltar para a versão anterior do Windows. A limpeza é feita pela "
            "Limpeza de Disco oficial do Windows. Precisa do modo administrador. Vem "
            "desmarcado por padrão.",
            ["Previous Installations"],
            lambda: [os.path.join(D, "Windows.old")],
            padrao=False),
    ]
    return cats


def arquivo_registro():
    return os.path.join(pasta_config(), "registro.txt")


def gravar_registro(linhas, maximo=3000):
    """Acrescenta as linhas ao registro de limpezas, guardando so as ultimas."""
    try:
        os.makedirs(pasta_config(), exist_ok=True)
        arq = arquivo_registro()
        anteriores = []
        if os.path.isfile(arq):
            with open(arq, "r", encoding="utf-8-sig", errors="ignore") as f:
                anteriores = f.read().splitlines()
        todas = (anteriores + linhas)[-maximo:]
        with open(arq, "w", encoding="utf-8-sig") as f:
            f.write("\n".join(todas) + "\n")
    except Exception:
        pass


# ----------------------------------------------------------------------
# Limpeza automatica (LSCleaner.exe /auto)
# ----------------------------------------------------------------------

def executar_auto():
    iniciar()
    cfg = ler_config()
    marcados = cfg.get("marcados")
    cats = montar_categorias()
    if isinstance(marcados, list):
        cats = [c for c in cats if c.chave in marcados]
    else:
        cats = [c for c in cats if c.padrao]
    em_exec = processos_em_execucao()
    linhas = ["", "=== Limpeza automática em %s%s ===" % (
        datetime.datetime.now().strftime("%d/%m/%Y %H:%M"),
        " (administrador)" if ADMIN else "")]
    total = 0
    for c in cats:
        try:
            r = c.analisar(em_exec, lambda: False)
            if r.pulado or r.itens == 0:
                linhas.append(r.texto())
                continue
            a, f, lib = limpar_resultado(r, em_exec, lambda: False, lambda n: None)
            total += lib
            linhas.append(linha_resultado(c, a, f, lib))
        except Exception as e:
            linhas.append("%s: erro: %s" % (c.nome, e))
    linhas.append("Total liberado: %s" % fmt_tamanho(total))
    gravar_registro(linhas)
