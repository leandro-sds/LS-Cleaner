# -*- coding: utf-8 -*-
"""
Motor do desinstalador do LS Cleaner (sem interface).

Seguranca:
- A lista de programas e lida do registro SOMENTE para leitura.
- A desinstalacao e feita pelo desinstalador oficial de cada programa.
- Apps da Microsoft: so os que o Windows permite remover, e nunca os
  essenciais (Loja, Seguranca do Windows, winget, bibliotecas).
- Restos de arquivos e pastas vao para a Lixeira (recuperaveis).
- Restos no registro: so chaves com relacao certa com o programa (nome exato
  do programa, ou fabricante + programa), nunca marcadas sozinhas, e sempre
  com copia .reg salva antes de apagar.
- Nada que ainda e usado por outro programa instalado entra na lista.
"""

import os
import re
import sys
import json
import time
import base64
import struct
import datetime
import unicodedata
import ctypes
from ctypes import wintypes

import motor as m

try:
    import winreg
except ImportError:
    winreg = None

UNINST = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"

CERTEZA, PROVAVEL, PARECIDO = "Certeza", "Provável", "Parecido"


# ----------------------------------------------------------------------
# Nomes
# ----------------------------------------------------------------------

GENERICOS = {
    "microsoft", "windows", "common", "commonfiles", "shared", "microsoftshared",
    "programs", "program", "programfiles", "programdata", "temp", "tmp", "cache",
    "packages", "packagecache", "windowsapps", "update", "updater", "updates",
    "installer", "installers", "setup", "app", "apps", "data", "users", "user",
    "system", "drivers", "driver", "tools", "tool", "software", "default", "config",
    "logs", "log", "bin", "lib", "google", "adobe", "intel", "nvidia", "amd",
    "realtek", "mozilla", "oracle", "java", "python", "node", "nodejs", "npm",
    "local", "roaming", "appdata", "documents", "desktop", "downloads", "crashdumps",
    "squirreltemp", "vendor", "plugins", "plugin", "runtime", "redist",
}

PALAVRAS_EMPRESA = {"inc", "corp", "corporation", "ltd", "llc", "gmbh", "co", "company",
                    "software", "sa", "ltda", "srl", "ag", "the", "limited", "technologies",
                    "technology", "group", "foundation", "project", "team", "developers"}


def _sem_acentos(t):
    return "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))


def _palavras(texto):
    t = _sem_acentos((texto or "").lower())
    t = re.sub(r"\(.*?\)|\[.*?\]", " ", t)
    t = re.sub(r"\bv?\d+(\.\d+)+[a-z0-9\-]*", " ", t)
    t = re.sub(r"\b(x64|x86|amd64|arm64|win64|win32|64[- ]?bits?|32[- ]?bits?|versao|version|"
               r"edition|edicao)\b", " ", t)
    return re.findall(r"[a-z0-9]+", t)


def normalizar(texto):
    return "".join(_palavras(texto))


def variantes_nome(nome, fabricante=""):
    """Formas normalizadas do nome do programa usadas para achar restos."""
    pal = _palavras(nome)
    pub = {w for w in _palavras(fabricante) if w not in PALAVRAS_EMPRESA}
    vs = {"".join(pal)}
    sem_pub = [w for w in pal if w not in pub]
    if sem_pub:
        vs.add("".join(sem_pub))
    return {v for v in vs if len(v) >= 4 and v not in GENERICOS}


def variantes_fabricante(fabricante):
    pal = _palavras(fabricante)
    vs = {"".join(pal), "".join(w for w in pal if w not in PALAVRAS_EMPRESA)}
    if pal and pal[0] not in PALAVRAS_EMPRESA and len(pal[0]) >= 4:
        vs.add(pal[0])
    return {v for v in vs if len(v) >= 3 and v not in PALAVRAS_EMPRESA and v not in GENERICOS}


# ----------------------------------------------------------------------
# Programas instalados (registro, so leitura)
# ----------------------------------------------------------------------

def _hk(raiz):
    return winreg.HKEY_LOCAL_MACHINE if raiz == "HKLM" else winreg.HKEY_CURRENT_USER


def _vista(v):
    return winreg.KEY_WOW64_32KEY if v == "32" else winreg.KEY_WOW64_64KEY


def _ler(k, nome, padrao=None):
    try:
        return winreg.QueryValueEx(k, nome)[0]
    except OSError:
        return padrao


def _subchaves(raiz, vista, caminho):
    nomes = []
    try:
        with winreg.OpenKey(_hk(raiz), caminho, 0, winreg.KEY_READ | _vista(vista)) as k:
            i = 0
            while True:
                try:
                    nomes.append(winreg.EnumKey(k, i))
                except OSError:
                    break
                i += 1
    except OSError:
        pass
    return nomes


def chave_existe(raiz, vista, caminho):
    try:
        with winreg.OpenKey(_hk(raiz), caminho, 0, winreg.KEY_READ | _vista(vista)):
            return True
    except OSError:
        return False


def _caminho_de_comando(valor):
    """Extrai o caminho de um executavel de uma linha de comando ou icone."""
    v = os.path.expandvars(str(valor or "")).strip()
    if not v:
        return ""
    if v.startswith('"'):
        return v[1:].split('"', 1)[0]
    v = re.sub(r",\s*-?\d+$", "", v)
    i = v.lower().find(".exe")
    if i >= 0:
        return v[:i + 4]
    return v.split(" ", 1)[0]


def _pasta_inferida(caminho):
    """Pasta de um executavel, se for uma pasta propria do programa."""
    if not caminho or not os.path.isabs(caminho):
        return ""
    pasta = os.path.dirname(caminho)
    if not pasta or not os.path.isdir(pasta):
        return ""
    r = m.norm(pasta)
    win = m.norm(m.P.get("windows", "C:\\Windows"))
    if r == win or r.startswith(win + os.sep):
        return ""
    if "package cache" in r or "\\installer\\" in r or "\\temp\\" in r:
        return ""
    return pasta


def listar_programas():
    progs = []
    vistos = set()
    for raiz, vista, origem in (("HKLM", "64", "todos os usuários"),
                                ("HKLM", "32", "todos os usuários, 32 bits"),
                                ("HKCU", "64", "só o usuário atual")):
        for sub in _subchaves(raiz, vista, UNINST):
            caminho = UNINST + "\\" + sub
            try:
                with winreg.OpenKey(_hk(raiz), caminho, 0, winreg.KEY_READ | _vista(vista)) as k:
                    nome = str(_ler(k, "DisplayName", "") or "").strip()
                    if not nome:
                        continue
                    if _ler(k, "SystemComponent", 0) == 1 or _ler(k, "ParentKeyName"):
                        continue
                    if str(_ler(k, "ReleaseType", "")).lower() in (
                            "update", "hotfix", "security update", "software update"):
                        continue
                    versao = str(_ler(k, "DisplayVersion", "") or "")
                    chave_dup = (nome.lower(), versao.lower())
                    if chave_dup in vistos:
                        continue
                    vistos.add(chave_dup)
                    msi = _ler(k, "WindowsInstaller", 0) == 1
                    desinst = str(_ler(k, "UninstallString", "") or "")
                    silencioso = str(_ler(k, "QuietUninstallString", "") or "")
                    local = str(_ler(k, "InstallLocation", "") or "").strip().strip('"')
                    local = os.path.normpath(os.path.expandvars(local)) if local else ""
                    icone = _caminho_de_comando(_ler(k, "DisplayIcon", ""))
                    inferido = False
                    if not local or not os.path.isdir(local):
                        local = ""
                        for cand in (icone, _caminho_de_comando(desinst)):
                            if os.path.basename(cand).lower() in ("msiexec.exe", "rundll32.exe"):
                                continue
                            p = _pasta_inferida(cand)
                            if p:
                                local, inferido = p, True
                                break
                    tam = _ler(k, "EstimatedSize", 0)
                    data = str(_ler(k, "InstallDate", "") or "")
                    progs.append({
                        "tipo": "programa", "nome": nome, "versao": versao,
                        "fabricante": str(_ler(k, "Publisher", "") or "").strip(),
                        "local": local, "local_inferido": inferido, "icone": icone,
                        "desinstalar": desinst, "silencioso": silencioso, "msi": msi,
                        "guid": sub if re.fullmatch(r"\{[0-9A-Fa-f\-]{36}\}", sub) else "",
                        "tamanho": int(tam) * 1024 if isinstance(tam, int) else 0,
                        "data": data, "raiz": raiz, "vista": vista, "chave": caminho,
                        "origem": origem,
                    })
            except OSError:
                continue
    progs.sort(key=lambda p: p["nome"].lower())
    return progs


def ainda_instalado(prog):
    if prog["tipo"] == "app":
        return app_instalado(prog["id"])
    return chave_existe(prog["raiz"], prog["vista"], prog["chave"])


def data_br(aaaammdd):
    if re.fullmatch(r"\d{8}", aaaammdd or ""):
        return "%s/%s/%s" % (aaaammdd[6:8], aaaammdd[4:6], aaaammdd[:4])
    return ""


# --- avisos e bloqueios -------------------------------------------------

def bloqueio(prog):
    """Motivo para NAO permitir desinstalar, ou None."""
    n = prog["nome"].lower()
    if n.startswith("ls cleaner"):
        return ("o LS Cleaner não pode desinstalar a si mesmo. Use as Configurações do "
                "Windows ou o Painel de Controle.")
    return None


def cautela(prog):
    """Aviso extra antes de desinstalar, ou None."""
    n = prog["nome"].lower()
    f = prog.get("fabricante", "").lower()
    if "nvda" in n or "nonvisual desktop access" in n:
        return ("ATENÇÃO: este é o leitor de telas NVDA. Se você desinstalar, o computador "
                "fica sem leitor de telas.")
    if n.startswith("jaws") or "freedom scientific" in f:
        return ("ATENÇÃO: este é o leitor de telas JAWS ou um componente dele. Sem ele, o "
                "computador pode ficar sem leitor de telas.")
    if any(x in n for x in ("visual c++", "redistributable", ".net", "runtime", "directx",
                            "webview2", "vcredist", "java ")):
        return ("ATENÇÃO: isto é uma biblioteca usada por outros programas. Outros programas "
                "podem parar de funcionar se ela for desinstalada.")
    if ("driver" in n or "chipset" in n or
            (any(x in f for x in ("realtek", "nvidia", "advanced micro devices", "amd", "intel"))
             and any(x in n for x in ("audio", "áudio", "graphics", "gráfico", "display",
                                      "control panel", "hd")))):
        return ("ATENÇÃO: isto parece ser um driver ou painel de hardware. Desinstalar pode "
                "deixar o computador sem som, sem vídeo ou sem rede.")
    return None


# ----------------------------------------------------------------------
# Apps da Microsoft e da Loja
# ----------------------------------------------------------------------

APPS_BLOQUEADOS = {
    "microsoft.windowsstore", "microsoft.desktopappinstaller", "microsoft.sechealthui",
    "microsoft.storepurchaseapp", "microsoft.winget.source", "microsoft.windows.shellexperiencehost",
}
APPS_PREFIXOS_BLOQUEADOS = (
    "microsoft.vclibs", "microsoft.ui.xaml", "microsoft.net.", "microsoft.windowsappruntime",
    "microsoft.winappruntime", "microsoft.services.store", "microsoft.directx", "windows.",
    "microsoftwindows.", "microsoft.windows.", "microsoft.aad.", "microsoft.accountscontrol",
    "microsoft.lockapp", "microsoft.ecapp", "microsoft.creddialoghost",
    "microsoft.win32webviewhost", "microsoft.xboxgamecallableui", "ncsiuwpapp",
    "microsoft.bioenrollment", "microsoft.microsoftedge", "microsoft.edge",
)
APPS_PERMITIDOS = {"microsoft.windows.photos", "microsoft.windows.devhome"}

NOMES_APPS = {
    "microsoft.bingweather": "Clima", "microsoft.bingnews": "Notícias",
    "microsoft.getstarted": "Dicas", "microsoft.gethelp": "Obter Ajuda",
    "microsoft.microsoftsolitairecollection": "Microsoft Solitaire Collection",
    "microsoft.people": "Pessoas", "microsoft.windowsfeedbackhub": "Hub de Comentários",
    "microsoft.zunemusic": "Media Player", "microsoft.zunevideo": "Filmes e TV",
    "microsoft.yourphone": "Vincular ao Celular", "microsoft.windowsmaps": "Mapas",
    "microsoft.microsoftofficehub": "Microsoft 365 (Office)", "microsoft.todos": "Microsoft To Do",
    "microsoft.powerautomatedesktop": "Power Automate", "clipchamp.clipchamp": "Clipchamp",
    "microsoft.549981c3f5f10": "Cortana", "microsoftcorporationii.quickassist": "Assistência Rápida",
    "microsoft.xboxapp": "Xbox", "microsoft.gamingapp": "Xbox", "microsoft.xbox.tcui": "Xbox (componente)",
    "microsoft.xboxgamingoverlay": "Xbox Game Bar", "microsoft.xboxidentityprovider": "Xbox (login)",
    "microsoft.xboxspeechtotextoverlay": "Xbox (voz)", "microsoft.windowsalarms": "Relógio",
    "microsoft.windowscamera": "Câmera", "microsoft.windowscalculator": "Calculadora",
    "microsoft.windowssoundrecorder": "Gravador de Som", "microsoft.windowsnotepad": "Bloco de Notas",
    "microsoft.paint": "Paint", "microsoft.screensketch": "Ferramenta de Captura",
    "microsoft.windows.photos": "Fotos", "microsoft.microsoftstickynotes": "Notas Autoadesivas",
    "microsoft.outlookforwindows": "Outlook (novo)", "microsoft.windowsterminal": "Terminal",
    "microsoft.copilot": "Copilot", "microsoftwindows.client.webexperience": "Widgets",
    "microsoft.onedrivesync": "OneDrive", "microsoft.skypeapp": "Skype",
    "microsoftteams": "Microsoft Teams (pessoal)", "microsoft.bingsearch": "Pesquisa do Bing",
    "microsoft.windows.devhome": "Dev Home", "microsoft.mixedreality.portal": "Portal de Realidade Misturada",
    "microsoft.wallet": "Carteira", "microsoft.messaging": "Mensagens",
    "microsoft.office.onenote": "OneNote", "microsoft.3dbuilder": "3D Builder",
    "microsoft.microsoft3dviewer": "Visualizador 3D", "microsoft.print3d": "Paint 3D",
    "microsoft.mspaint": "Paint 3D", "microsoft.oneconnect": "Planos Móveis",
}


def app_bloqueado(app_id):
    i = app_id.lower()
    if i in APPS_PERMITIDOS:
        return False
    return i in APPS_BLOQUEADOS or i.startswith(APPS_PREFIXOS_BLOQUEADOS)


def _powershell(script, timeout=600):
    cod = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    r = m.rodar(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                 "-EncodedCommand", cod], timeout=timeout)
    return r.returncode, r.stdout.decode("utf-8", errors="ignore"), \
        r.stderr.decode("utf-8", errors="ignore")


PS_LISTAR_APPS = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ProgressPreference = 'SilentlyContinue'
$nomes = @{}
try {
  Get-StartApps | ForEach-Object {
    if ($_.AppID -match '^([^!]+)!') { if (-not $nomes.ContainsKey($matches[1])) { $nomes[$matches[1]] = $_.Name } }
  }
} catch {}
$lista = @(Get-AppxPackage | Where-Object { -not $_.IsFramework -and -not $_.NonRemovable -and $_.SignatureKind -ne 'System' } | ForEach-Object {
  [PSCustomObject]@{
    Nome = $nomes[$_.PackageFamilyName]; Id = $_.Name; Familia = $_.PackageFamilyName
    Versao = [string]$_.Version; Fabricante = [string]$_.Publisher; Local = [string]$_.InstallLocation
  }
})
ConvertTo-Json -InputObject $lista -Depth 2 -Compress
"""


def listar_apps():
    try:
        rc, saida, erro = _powershell(PS_LISTAR_APPS, timeout=300)
        dados = json.loads(saida.strip() or "[]")
    except Exception:
        return []
    if isinstance(dados, dict):
        dados = [dados]
    apps = {}
    for d in dados:
        app_id = d.get("Id") or ""
        if not app_id or app_bloqueado(app_id):
            continue
        fam = d.get("Familia") or ""
        if fam in apps:
            continue
        pub = d.get("Fabricante") or ""
        mt = re.search(r"CN=([^,]+)", pub)
        nome = d.get("Nome") or NOMES_APPS.get(app_id.lower()) or app_id
        apps[fam] = {"tipo": "app", "nome": nome, "id": app_id, "familia": fam,
                     "versao": d.get("Versao") or "", "fabricante": mt.group(1) if mt else pub,
                     "local": d.get("Local") or "", "tamanho": 0}
    return sorted(apps.values(), key=lambda a: a["nome"].lower())


def cautela_app(app):
    i = app["id"].lower()
    if "extension" in i or i.endswith("codec"):
        return ("ATENÇÃO: isto é uma extensão de vídeo ou imagem (codec). Sem ela, alguns "
                "vídeos e fotos podem não abrir.")
    if i in ("microsoft.windowsnotepad", "microsoft.windowscalculator", "microsoft.windowsterminal",
             "microsoft.screensketch", "microsoft.paint", "microsoft.windows.photos"):
        return "Este aplicativo é bastante usado. Se precisar dele depois, reinstale pela Loja."
    return None


def app_instalado(app_id):
    try:
        rc, saida, _ = _powershell("[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
                                   "if (Get-AppxPackage -Name '%s') { 'SIM' } else { 'NAO' }"
                                   % app_id.replace("'", "''"), timeout=120)
        return "SIM" in saida
    except Exception:
        return True


def remover_app(app):
    """Remove o app para o usuario atual. Retorna (ok, mensagem)."""
    script = ("$ProgressPreference='SilentlyContinue'; "
              "Get-AppxPackage -Name '%s' | Remove-AppxPackage -ErrorAction Stop"
              % app["id"].replace("'", "''"))
    try:
        rc, saida, erro = _powershell(script, timeout=900)
    except Exception as e:
        return False, str(e)
    if app_instalado(app["id"]):
        return False, (erro or saida).strip()[:400]
    return True, ""


# ----------------------------------------------------------------------
# Ponto de restauracao
# ----------------------------------------------------------------------

def criar_ponto_restauracao(descricao):
    """Retorna 'criado', 'recente' (ja existe um das ultimas 24 h) ou 'falhou'."""
    d = descricao.replace("'", "''")[:200]
    script = ("$ProgressPreference='SilentlyContinue'; $w=$null; "
              "try { Checkpoint-Computer -Description '%s' -RestorePointType "
              "'APPLICATION_UNINSTALL' -WarningVariable w -WarningAction SilentlyContinue "
              "-ErrorAction Stop; if ($w) { 'RECENTE' } else { 'CRIADO' } } "
              "catch { 'FALHOU' }" % d)
    try:
        rc, saida, _ = _powershell(script, timeout=900)
    except Exception:
        return "falhou"
    if "CRIADO" in saida:
        return "criado"
    if "RECENTE" in saida:
        return "recente"
    return "falhou"


# ----------------------------------------------------------------------
# Executar o desinstalador oficial
# ----------------------------------------------------------------------

def dividir_comando(cmd):
    cmd = os.path.expandvars(cmd or "").strip()
    if cmd.startswith('"'):
        fim = cmd.find('"', 1)
        if fim < 0:
            return cmd.strip('"'), ""
        return cmd[1:fim], cmd[fim + 1:].strip()
    i = cmd.lower().find(".exe")
    if i >= 0:
        return cmd[:i + 4], cmd[i + 4:].strip()
    partes = cmd.split(" ", 1)
    return partes[0], (partes[1] if len(partes) > 1 else "")


def tem_modo_silencioso(prog):
    return bool((prog.get("msi") and prog.get("guid")) or prog.get("silencioso"))


def comando_desinstalar(prog, silencioso=False):
    """(exe, argumentos) ou (None, motivo). Com silencioso=True usa o modo
    silencioso OFICIAL do programa, quando ele informa um."""
    if prog["msi"] and prog["guid"]:
        if silencioso:
            return "msiexec.exe", "/x %s /qb /norestart" % prog["guid"]
        return "msiexec.exe", "/x %s" % prog["guid"]
    if silencioso and prog.get("silencioso"):
        exe, args = dividir_comando(prog["silencioso"])
        if not os.path.dirname(exe) or os.path.isfile(exe):
            return exe, args
    if not prog["desinstalar"]:
        return None, "este programa não informa um desinstalador"
    exe, args = dividir_comando(prog["desinstalar"])
    base = os.path.basename(exe).lower()
    if base in ("msiexec.exe", "msiexec"):
        args = re.sub(r"(?i)/i\s*(\{)", r"/x \1", args)
        return "msiexec.exe", args
    if os.path.dirname(exe) and not os.path.isfile(exe):
        return None, "o desinstalador deste programa não existe mais (%s)" % exe
    return exe, args


class SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
        ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR),
        ("lpParameters", wintypes.LPCWSTR), ("lpDirectory", wintypes.LPCWSTR),
        ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p),
        ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY), ("dwHotKey", wintypes.DWORD),
        ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE),
    ]


def iniciar_processo(exe, args, hwnd=None):
    """Abre o desinstalador (o Windows pede permissao se ele precisar).
    Retorna o identificador do processo. Gera OSError se falhar."""
    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x40 | 0x100                    # NOCLOSEPROCESS | NOASYNC
    info.hwnd = hwnd
    info.lpVerb = "open"
    info.lpFile = exe
    info.lpParameters = args or None
    pasta = os.path.dirname(exe)
    info.lpDirectory = pasta if pasta and os.path.isdir(pasta) else None
    info.nShow = 1
    fn = ctypes.windll.shell32.ShellExecuteExW
    fn.argtypes = [ctypes.POINTER(SHELLEXECUTEINFOW)]
    if not fn(ctypes.byref(info)):
        erro = ctypes.GetLastError()
        if erro == 1223:
            raise OSError("a permissão foi negada no aviso do Windows")
        raise OSError("não foi possível abrir o desinstalador (erro %d)" % erro)
    return info.hProcess


def processo_terminou(h):
    if not h:
        return True
    f = ctypes.windll.kernel32.WaitForSingleObject
    f.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    f.restype = wintypes.DWORD
    return f(h, 0) == 0


def fechar_processo(h):
    if h:
        try:
            ctypes.windll.kernel32.CloseHandle(wintypes.HANDLE(h))
        except Exception:
            pass


# ----------------------------------------------------------------------
# Atalhos (.lnk): leitura do caminho de destino sem COM
# ----------------------------------------------------------------------

def alvo_atalho(caminho):
    """Retorna o caminho de destino de um .lnk, ou None se nao conseguir ler."""
    try:
        with open(caminho, "rb") as f:
            d = f.read(65536)
        if len(d) < 0x4C or struct.unpack_from("<I", d, 0)[0] != 0x4C:
            return None
        flags = struct.unpack_from("<I", d, 0x14)[0]
        pos = 0x4C
        if flags & 0x1:                                  # HasLinkTargetIDList
            pos += 2 + struct.unpack_from("<H", d, pos)[0]
        if not flags & 0x2:                              # HasLinkInfo
            return None
        li = pos
        tam_cab = struct.unpack_from("<I", d, li + 4)[0]
        li_flags = struct.unpack_from("<I", d, li + 8)[0]
        if not li_flags & 0x1:                           # VolumeIDAndLocalBasePath
            return None
        if tam_cab >= 0x24:
            off_u = struct.unpack_from("<I", d, li + 28)[0]
            if off_u:
                ini = li + off_u
                fim = ini
                while fim + 1 < len(d) and d[fim:fim + 2] != b"\x00\x00":
                    fim += 2
                return d[ini:fim].decode("utf-16-le", errors="ignore") or None
        off = struct.unpack_from("<I", d, li + 16)[0]
        ini = li + off
        fim = d.index(b"\x00", ini)
        return d[ini:fim].decode("mbcs" if sys.platform == "win32" else "latin-1",
                                 errors="ignore") or None
    except Exception:
        return None


# ----------------------------------------------------------------------
# Busca de restos
# ----------------------------------------------------------------------

def _raizes_pastas():
    L = m.P.get("local", "")
    return [p for p in (m.P.get("programfiles"), m.P.get("programfilesx86"), m.P.get("programdata"),
                        m.P.get("roaming"), L, os.path.join(L, "Programs") if L else "") if p]


def _raizes_atalhos():
    R, PD = m.P.get("roaming", ""), m.P.get("programdata", "")
    publico = os.path.join(os.environ.get("PUBLIC", r"C:\Users\Public"), "Desktop")
    menus = [os.path.join(R, "Microsoft", "Windows", "Start Menu", "Programs"),
             os.path.join(PD, "Microsoft", "Windows", "Start Menu", "Programs")]
    areas = [m.P.get("desktop", ""), publico]
    return [p for p in menus if p], [p for p in areas if p]


def pode_remover_resto(caminho):
    """Trava final: nunca deixa remover pastas do sistema ou pastas-raiz."""
    try:
        if not m.unidade_fixa(caminho):
            return False
        r = m.norm(caminho)
    except Exception:
        return False
    resto = os.path.splitdrive(r)[1]
    if resto.strip("\\/") == "" or r.count(os.sep) < 2:
        return False
    win = m.norm(m.P.get("windows", "C:\\Windows"))
    if r == win or r.startswith(win + os.sep):
        return False
    if r in m.PROTEGIDAS:
        return False
    for p in m.PROTEGIDAS:
        if p.startswith(r + os.sep):
            return False
    menus, areas = _raizes_atalhos()
    raizes = {m.norm(p) for p in _raizes_pastas() + menus + areas}
    if r in raizes:
        return False
    return True


def _dentro_ou_igual(a, b):
    a, b = m.norm(a), m.norm(b)
    return a == b or a.startswith(b + os.sep)


class Contexto:
    """Informacoes dos OUTROS programas instalados, para nunca mexer no que e deles."""

    def __init__(self, prog, outros):
        self.prog = prog
        self.vars = variantes_nome(prog["nome"], prog.get("fabricante", ""))
        self.vars_pub = variantes_fabricante(prog.get("fabricante", ""))
        self.outros_vars = set()
        self.outros_locais = []
        self.outros_pub = set()
        for o in outros:
            self.outros_vars |= variantes_nome(o["nome"], o.get("fabricante", ""))
            self.outros_vars.add(normalizar(o["nome"]))
            for c in (o.get("local"), _pasta_inferida(o.get("icone", ""))):
                if c:
                    self.outros_locais.append(c)
        # se outro programa tem o mesmo nome normalizado, o nome nao e confiavel
        self.vars -= self.outros_vars

    def usado_por_outro(self, caminho):
        for loc in self.outros_locais:
            if _dentro_ou_igual(loc, caminho):
                return True
        return False


def eh_dados_usuario(caminho):
    """Pastas em AppData (fora de AppData\\Local\\Programs) costumam guardar perfis e
    configuracoes. Mesmo com certeza, nunca vem marcadas sozinhas."""
    L = m.P.get("local", "")
    progs_local = os.path.join(L, "Programs") if L else ""
    if progs_local and _dentro_ou_igual(caminho, progs_local):
        return False
    for raiz in (m.P.get("roaming"), L):
        if raiz and _dentro_ou_igual(caminho, raiz):
            return True
    return False


def marcado_por_padrao(item):
    return (item["nivel"] == CERTEZA and item["tipo"] in ("pasta", "atalho")
            and not item.get("dados_usuario"))


def _item_pasta(caminho, nivel, motivo, cancelado):
    tam, _ = m.dir_tamanho(caminho, cancelado)
    return {"tipo": "pasta", "caminho": caminho, "nivel": nivel, "motivo": motivo,
            "tamanho": tam, "texto": caminho, "dados_usuario": eh_dados_usuario(caminho)}


def restos_arquivos(ctx, cancelado=lambda: False):
    prog = ctx.prog
    itens = []
    vistos = set()

    def add(caminho, nivel, motivo, tipo="pasta"):
        k = m.norm(caminho)
        if k in vistos or not pode_remover_resto(caminho) or ctx.usado_por_outro(caminho):
            return
        for v in list(vistos):
            if k.startswith(v + os.sep):
                return                  # ja esta dentro de uma pasta da lista
        vistos.add(k)
        if tipo == "pasta":
            itens.append(_item_pasta(caminho, nivel, motivo, cancelado))
        else:
            try:
                tam = os.path.getsize(caminho)
            except OSError:
                tam = 0
            itens.append({"tipo": tipo, "caminho": caminho, "nivel": nivel, "motivo": motivo,
                          "tamanho": tam, "texto": caminho})

    # 1) pasta de instalacao que sobrou
    local = prog.get("local")
    if local and os.path.isdir(local):
        base = normalizar(os.path.basename(local))
        if base in GENERICOS or len(base) < 3:
            add(local, PARECIDO, "pasta informada pelo programa, mas com nome genérico")
        elif prog.get("local_inferido") and base not in ctx.vars:
            add(local, PROVAVEL, "pasta onde ficava o desinstalador ou o ícone do programa")
        else:
            add(local, CERTEZA, "pasta de instalação do programa que ficou para trás")

    # 2) pastas com o nome do programa (ou fabricante + programa)
    for raiz in _raizes_pastas():
        if cancelado():
            break
        try:
            entradas = [e for e in os.scandir(raiz) if e.is_dir(follow_symlinks=False)]
        except OSError:
            continue
        for e in entradas:
            n = normalizar(e.name)
            if not n or n in GENERICOS:
                continue
            if n in ctx.vars:
                add(e.path, CERTEZA, "pasta com o nome exato do programa")
            elif n in ctx.vars_pub and n not in ctx.outros_vars:
                try:
                    filhos = [f for f in os.scandir(e.path) if f.is_dir(follow_symlinks=False)]
                except OSError:
                    filhos = []
                for f in filhos:
                    if normalizar(f.name) in ctx.vars:
                        add(f.path, CERTEZA, "pasta do programa dentro da pasta do fabricante")
            elif len(n) >= 5 and any((n.startswith(v) or v.startswith(n)) and len(v) >= 5
                                     for v in ctx.vars) and n not in ctx.outros_vars:
                add(e.path, PARECIDO, "pasta com nome parecido com o do programa")

    # 3) atalhos quebrados no menu Iniciar e na Area de Trabalho
    menus, areas = _raizes_atalhos()

    def ver_atalho(caminho):
        alvo = alvo_atalho(caminho)
        nome = normalizar(os.path.splitext(os.path.basename(caminho))[0])
        if alvo:
            if os.path.exists(alvo):
                return
            if local and _dentro_ou_igual(alvo, local):
                add(caminho, CERTEZA, "atalho que apontava para a pasta do programa", "atalho")
            elif nome in ctx.vars:
                add(caminho, CERTEZA, "atalho quebrado com o nome do programa", "atalho")
        elif nome in ctx.vars:
            add(caminho, PARECIDO, "atalho com o nome do programa (destino não pôde ser lido)",
                "atalho")

    for menu in menus:
        try:
            for e in os.scandir(menu):
                if e.is_dir(follow_symlinks=False):
                    n = normalizar(e.name)
                    if n in ctx.vars or (n in ctx.vars_pub and n not in ctx.outros_vars):
                        lnks = []
                        for raiz_w, _, arqs in os.walk(e.path):
                            lnks += [os.path.join(raiz_w, a) for a in arqs if a.lower().endswith(".lnk")]
                        quebrados = [a for a in lnks if alvo_atalho(a) and not os.path.exists(alvo_atalho(a))]
                        if lnks and len(quebrados) == len(lnks):
                            add(e.path, CERTEZA, "pasta do menu Iniciar só com atalhos quebrados")
                        else:
                            for a in lnks:
                                ver_atalho(a)
                elif e.name.lower().endswith(".lnk"):
                    ver_atalho(e.path)
        except OSError:
            continue
    for area in areas:
        try:
            for e in os.scandir(area):
                if e.is_file() and e.name.lower().endswith(".lnk"):
                    ver_atalho(e.path)
        except OSError:
            continue
    return itens


REG_PROIBIDAS = {"microsoft", "windows", "classes", "policies", "wow6432node", "clients",
                 "registeredapplications", "odbc", "khronos", "intel", "partner", "description",
                 "secure", "setup", "default", "system", "software", "wow", "cxinternal"}


def nome_reg(raiz, vista, caminho):
    completo = "HKEY_LOCAL_MACHINE" if raiz == "HKLM" else "HKEY_CURRENT_USER"
    if raiz == "HKLM" and vista == "32" and caminho.lower().startswith("software\\"):
        caminho = "SOFTWARE\\WOW6432Node" + caminho[len("software"):]
    return completo + "\\" + caminho


def restos_registro(ctx, desinstalador_sumiu=False):
    """Somente chaves com relacao certa com o programa."""
    itens = []
    vistos = set()

    def add(raiz, vista, caminho, motivo):
        texto = nome_reg(raiz, vista, caminho)
        if texto.lower() in vistos:
            return
        vistos.add(texto.lower())
        itens.append({"tipo": "registro", "raiz": raiz, "vista": vista, "caminho": caminho,
                      "nivel": CERTEZA, "motivo": motivo, "tamanho": 0, "texto": texto})

    for raiz, vista in (("HKCU", "64"), ("HKLM", "64"), ("HKLM", "32")):
        for nome in _subchaves(raiz, vista, "Software"):
            n = normalizar(nome)
            if nome.lower() in REG_PROIBIDAS or not n or n in GENERICOS:
                continue
            if n in ctx.vars:
                add(raiz, vista, "Software\\" + nome, "chave com o nome exato do programa")
            elif n in ctx.vars_pub and n not in ctx.outros_vars:
                for filho in _subchaves(raiz, vista, "Software\\" + nome):
                    if normalizar(filho) in ctx.vars:
                        add(raiz, vista, "Software\\%s\\%s" % (nome, filho),
                            "chave do programa dentro da chave do fabricante")
    # entrada de desinstalacao que ficou orfa (desinstalador nao existe mais)
    prog = ctx.prog
    if prog.get("tipo") == "programa" and desinstalador_sumiu and \
            chave_existe(prog["raiz"], prog["vista"], prog["chave"]):
        add(prog["raiz"], prog["vista"], prog["chave"],
            "entrada que ainda aparece em Adicionar ou remover programas, mas o programa não existe mais")
    return itens


def restos_app(app):
    itens = []
    pasta = os.path.join(m.P.get("local", ""), "Packages", app.get("familia", ""))
    if app.get("familia") and os.path.isdir(pasta) and pode_remover_resto(pasta):
        itens.append(_item_pasta(pasta, CERTEZA, "dados do aplicativo que ficaram para trás",
                                 lambda: False))
    return itens


# ----------------------------------------------------------------------
# Remocao dos restos
# ----------------------------------------------------------------------

def pasta_backups():
    return os.path.join(m.pasta_config(), "Cópias do registro")


def remover_restos(itens, nome_programa, hwnd=None):
    """Arquivos e pastas: Lixeira. Registro: copia .reg e depois apaga.
    Retorna (linhas_de_resultado, pasta_da_copia_ou_None)."""
    linhas = []
    arquivos = [i for i in itens if i["tipo"] != "registro"]
    chaves = [i for i in itens if i["tipo"] == "registro"]

    validos = [i for i in arquivos if pode_remover_resto(i["caminho"]) and os.path.exists(i["caminho"])]
    if validos:
        m.enviar_para_lixeira([i["caminho"] for i in validos], hwnd)
        for i in validos:
            if os.path.exists(i["caminho"]):
                linhas.append("Não removido (em uso?): %s" % i["caminho"])
            else:
                linhas.append("Enviado para a Lixeira: %s" % i["caminho"])
                pai = os.path.dirname(i["caminho"])
                try:
                    if pode_remover_resto(pai) and not os.listdir(pai):
                        os.rmdir(pai)       # pasta do fabricante que ficou vazia
                except OSError:
                    pass

    pasta = None
    if chaves:
        carimbo = datetime.datetime.now().strftime("%Y-%m-%d %H-%M-%S")
        nome_seguro = re.sub(r'[\\/:*?"<>|]', "_", nome_programa)[:60]
        pasta = os.path.join(pasta_backups(), "%s %s" % (carimbo, nome_seguro))
        os.makedirs(pasta, exist_ok=True)
        for n, c in enumerate(chaves, 1):
            chave = "%s\\%s" % (c["raiz"], c["caminho"])
            arq = os.path.join(pasta, "%02d %s.reg" % (n, re.sub(r'[\\/:*?"<>|]', "_", c["caminho"])[-80:]))
            try:
                r = m.rodar(["reg", "export", chave, arq, "/y", "/reg:%s" % c["vista"]], timeout=120)
                if r.returncode != 0 or not os.path.isfile(arq):
                    linhas.append("Registro NÃO apagado (não deu para salvar a cópia): %s" % c["texto"])
                    continue
                r = m.rodar(["reg", "delete", chave, "/f", "/reg:%s" % c["vista"]], timeout=120)
                if r.returncode == 0:
                    linhas.append("Registro apagado (com cópia): %s" % c["texto"])
                else:
                    linhas.append("Registro não apagado (sem permissão?): %s" % c["texto"])
            except Exception as e:
                linhas.append("Registro não apagado: %s (%s)" % (c["texto"], e))
    return linhas, pasta
