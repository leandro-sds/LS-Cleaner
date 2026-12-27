# -*- coding: utf-8 -*-
"""Ferramentas extras do LS Cleaner (diálogos acessíveis)."""

import os
import re
import sys
import stat
import time
import heapq
import hashlib
import threading
import subprocess
from collections import defaultdict

import wx

import motor as m
import leitor

try:
    import winreg
except ImportError:
    winreg = None


def aviso(pai, texto, icone=wx.ICON_INFORMATION):
    wx.MessageBox(texto, m.APP_NOME, wx.OK | icone, pai)


def perguntar(pai, texto, sim="&Sim", nao="&Não"):
    dlg = wx.MessageDialog(pai, texto, m.APP_NOME, wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING)
    dlg.SetYesNoLabels(sim, nao)
    r = dlg.ShowModal()
    dlg.Destroy()
    return r == wx.ID_YES


# ======================================================================
# Sites para manter conectado
# ======================================================================

class DialogoSites(wx.Dialog):
    def __init__(self, pai):
        super().__init__(pai, title="Sites para manter conectado", size=(520, 460))
        self.sites = list(m.MANTER_SITES)
        p = wx.Panel(self)
        info = wx.StaticText(p, label=(
            "Os cookies destes sites NÃO são apagados, então você continua logado neles.\n"
            "Digite só o domínio, por exemplo: google.com, youtube.com, github.com.\n"
            "Para o Gmail, adicione google.com."))
        lbl_lista = wx.StaticText(p, label="&Sites mantidos:")
        self.lista = wx.ListBox(p, choices=self.sites)
        lbl_novo = wx.StaticText(p, label="&Novo site:")
        self.novo = wx.TextCtrl(p, style=wx.TE_PROCESS_ENTER)
        bt_add = wx.Button(p, label="&Adicionar")
        bt_rem = wx.Button(p, label="&Remover selecionado")
        bt_ok = wx.Button(p, wx.ID_OK, "&Salvar")
        bt_cancel = wx.Button(p, wx.ID_CANCEL, "&Cancelar")

        s = wx.BoxSizer(wx.VERTICAL)
        s.Add(info, 0, wx.ALL, 8)
        s.Add(lbl_lista, 0, wx.LEFT, 8)
        s.Add(self.lista, 1, wx.EXPAND | wx.ALL, 8)
        s.Add(lbl_novo, 0, wx.LEFT, 8)
        s.Add(self.novo, 0, wx.EXPAND | wx.ALL, 8)
        l = wx.BoxSizer(wx.HORIZONTAL)
        for b in (bt_add, bt_rem, bt_ok, bt_cancel):
            l.Add(b, 0, wx.RIGHT, 6)
        s.Add(l, 0, wx.ALL, 8)
        p.SetSizer(s)

        bt_add.Bind(wx.EVT_BUTTON, self._adicionar)
        self.novo.Bind(wx.EVT_TEXT_ENTER, self._adicionar)
        bt_rem.Bind(wx.EVT_BUTTON, self._remover)
        self.lista.Bind(wx.EVT_KEY_DOWN, self._tecla)
        if self.sites:
            self.lista.SetSelection(0)
            self.lista.SetFocus()
        else:
            self.novo.SetFocus()

    def _adicionar(self, evt=None):
        d = m.normalizar_dominio(self.novo.GetValue())
        if not d or "." not in d:
            aviso(self, "Digite um domínio válido, por exemplo: google.com")
            self.novo.SetFocus()
            return
        if d not in self.sites:
            self.sites.append(d)
            self.sites.sort()
            self.lista.Set(self.sites)
        self.lista.SetStringSelection(d)
        self.novo.SetValue("")
        self.novo.SetFocus()

    def _remover(self, evt=None):
        i = self.lista.GetSelection()
        if i == wx.NOT_FOUND:
            return
        del self.sites[i]
        self.lista.Set(self.sites)
        if self.sites:
            self.lista.SetSelection(min(i, len(self.sites) - 1))
        self.lista.SetFocus()

    def _tecla(self, evt):
        if evt.GetKeyCode() == wx.WXK_DELETE:
            self._remover()
        else:
            evt.Skip()


# ======================================================================
# Programas que iniciam com o Windows
# ======================================================================

RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
APROVADOS = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved"


def _hkey(nome):
    return winreg.HKEY_CURRENT_USER if nome == "HKCU" else winreg.HKEY_LOCAL_MACHINE


def _ler_estado(raiz, sub, nome):
    try:
        with winreg.OpenKey(_hkey(raiz), APROVADOS + "\\" + sub, 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            dados, _ = winreg.QueryValueEx(k, nome)
            if isinstance(dados, bytes) and dados:
                return not (dados[0] & 1)
    except OSError:
        pass
    return True


def _gravar_estado(raiz, sub, nome, ativo):
    """Mesmo método do Gerenciador de Tarefas: só marca como ativado ou
    desativado. Nada é apagado; dá para voltar atrás a qualquer momento."""
    if ativo:
        dados = b"\x02" + b"\x00" * 11
    else:
        ft = int((time.time() + 11644473600) * 10 ** 7)
        dados = b"\x03\x00\x00\x00" + ft.to_bytes(8, "little")
    with winreg.CreateKeyEx(_hkey(raiz), APROVADOS + "\\" + sub, 0,
                            winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY) as k:
        winreg.SetValueEx(k, nome, 0, winreg.REG_BINARY, dados)


def ler_inicializacao():
    itens = []
    fontes = [
        ("HKCU", "Run", winreg.KEY_WOW64_64KEY, "usuário atual"),
        ("HKLM", "Run", winreg.KEY_WOW64_64KEY, "todos os usuários"),
        ("HKLM", "Run32", winreg.KEY_WOW64_32KEY, "todos os usuários, 32 bits"),
    ]
    for raiz, sub, vista, onde in fontes:
        try:
            with winreg.OpenKey(_hkey(raiz), RUN, 0, winreg.KEY_READ | vista) as k:
                i = 0
                while True:
                    try:
                        nome, valor, _ = winreg.EnumValue(k, i)
                    except OSError:
                        break
                    i += 1
                    if not nome:
                        continue
                    itens.append({"nome": nome, "comando": str(valor), "raiz": raiz, "sub": sub,
                                  "onde": onde, "ativo": _ler_estado(raiz, sub, nome)})
        except OSError:
            pass
    for pasta, raiz, onde in ((m.P.get("startup"), "HKCU", "pasta Inicializar do usuário"),
                              (m.P.get("common_startup"), "HKLM", "pasta Inicializar de todos")):
        if not pasta or not os.path.isdir(pasta):
            continue
        try:
            for e in os.scandir(pasta):
                if e.is_file() and e.name.lower() != "desktop.ini":
                    itens.append({"nome": e.name, "comando": e.path, "raiz": raiz,
                                  "sub": "StartupFolder", "onde": onde,
                                  "ativo": _ler_estado(raiz, "StartupFolder", e.name)})
        except OSError:
            pass
    itens.sort(key=lambda x: x["nome"].lower())
    return itens


class DialogoInicializacao(wx.Dialog):
    def __init__(self, pai):
        super().__init__(pai, title="Programas que iniciam com o Windows", size=(640, 520))
        p = wx.Panel(self)
        info = wx.StaticText(p, label=(
            "Marcado = abre junto com o Windows. Desmarque o que você não precisa ao ligar o "
            "computador.\nNada é apagado: é o mesmo ajuste do Gerenciador de Tarefas e pode ser "
            "desfeito a qualquer momento.\nCuidado: mantenha marcado antivírus, NVDA, drivers "
            "de som e de vídeo."))
        lbl = wx.StaticText(p, label="&Programas (Espaço ativa ou desativa):")
        self.lista = wx.CheckListBox(p)
        lbl_det = wx.StaticText(p, label="&Detalhes:")
        self.det = wx.TextCtrl(p, style=wx.TE_MULTILINE | wx.TE_READONLY, size=(-1, 80))
        bt_atual = wx.Button(p, label="&Atualizar lista")
        bt_fechar = wx.Button(p, wx.ID_CANCEL, "&Fechar")
        s = wx.BoxSizer(wx.VERTICAL)
        s.Add(info, 0, wx.ALL, 8)
        s.Add(lbl, 0, wx.LEFT, 8)
        s.Add(self.lista, 1, wx.EXPAND | wx.ALL, 8)
        s.Add(lbl_det, 0, wx.LEFT, 8)
        s.Add(self.det, 0, wx.EXPAND | wx.ALL, 8)
        l = wx.BoxSizer(wx.HORIZONTAL)
        l.Add(bt_atual, 0, wx.RIGHT, 6)
        l.Add(bt_fechar, 0)
        s.Add(l, 0, wx.ALL, 8)
        p.SetSizer(s)
        self.lista.Bind(wx.EVT_LISTBOX, self._detalhes)
        self.lista.Bind(wx.EVT_CHECKLISTBOX, self._alternar)
        bt_atual.Bind(wx.EVT_BUTTON, lambda e: self._carregar())
        self._carregar()
        self.lista.SetFocus()

    def _rotulo(self, it):
        return "%s (%s)" % (it["nome"], it["onde"])

    def _carregar(self):
        self.itens = ler_inicializacao()
        self.lista.Set([self._rotulo(i) for i in self.itens])
        for n, it in enumerate(self.itens):
            self.lista.Check(n, it["ativo"])
        if self.itens:
            self.lista.SetSelection(0)
            self._mostrar(0)
        else:
            self.det.SetValue("Nenhum programa encontrado.")

    def _mostrar(self, n):
        if 0 <= n < len(self.itens):
            it = self.itens[n]
            self.det.SetValue("%s\nEstado: %s\nOnde: %s\nComando: %s" % (
                it["nome"], "ativado" if it["ativo"] else "desativado", it["onde"], it["comando"]))

    def _detalhes(self, evt):
        self._mostrar(evt.GetSelection())

    def _alternar(self, evt):
        n = evt.GetSelection()
        it = self.itens[n]
        novo = self.lista.IsChecked(n)
        try:
            _gravar_estado(it["raiz"], it["sub"], it["nome"], novo)
            it["ativo"] = novo
        except PermissionError:
            self.lista.Check(n, it["ativo"])
            aviso(self, "Este programa vale para todos os usuários é só pode ser alterado no "
                        "modo administrador.", wx.ICON_WARNING)
        except OSError as e:
            self.lista.Check(n, it["ativo"])
            aviso(self, "Não foi possível alterar: %s" % e, wx.ICON_ERROR)
        self._mostrar(n)


# ======================================================================
# Analisador de disco
# ======================================================================

class No:
    __slots__ = ("nome", "caminho", "pai", "filhos", "tamanho")

    def __init__(self, nome, caminho, pai):
        self.nome = nome
        self.caminho = caminho
        self.pai = pai
        self.filhos = []
        self.tamanho = 0


def escanear_disco(raiz, cancelado, progresso, max_arquivos=300):
    topo = No(raiz, raiz, None)
    ordem = [topo]
    pilha = [topo]
    maiores = []
    cont = 0
    while pilha:
        if cancelado():
            return None, []
        no = pilha.pop()
        try:
            with os.scandir(no.caminho) as it:
                entradas = list(it)
        except OSError:
            continue
        for e in entradas:
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if m.eh_link(st):
                continue
            if stat.S_ISDIR(st.st_mode):
                f = No(e.name, e.path, no)
                no.filhos.append(f)
                pilha.append(f)
                ordem.append(f)
            else:
                no.tamanho += st.st_size
                cont += 1
                item = (st.st_size, e.path)
                if len(maiores) < max_arquivos:
                    heapq.heappush(maiores, item)
                elif item[0] > maiores[0][0]:
                    heapq.heapreplace(maiores, item)
                if cont % 3000 == 0:
                    progresso(cont, e.path)
    for no in reversed(ordem):
        if no.pai:
            no.pai.tamanho += no.tamanho
    maiores.sort(reverse=True)
    return topo, maiores


class DialogoAnalisador(wx.Dialog):
    def __init__(self, pai):
        super().__init__(pai, title="Analisador de disco", size=(720, 640))
        self.raiz = m.P.get("drive_sistema", "C:\\")
        self.topo = None
        self.atual = None
        self.itens = []
        self.maiores = []
        self.trabalhando = False
        self.cancelar = threading.Event()
        self.ultima_lista = None

        p = wx.Panel(self)
        lbl_pasta = wx.StaticText(p, label="Pasta ou disco a analisar:")
        self.pasta = wx.TextCtrl(p, value=self.raiz, style=wx.TE_READONLY)
        bt_escolher = wx.Button(p, label="&Escolher pasta...")
        self.bt_analisar = wx.Button(p, label="A&nalisar")
        self.bt_cancelar = wx.Button(p, label="&Cancelar")
        self.status = wx.StaticText(p, label="Escolha Analisar para ver o que ocupa espaço.")
        self.gauge = wx.Gauge(p, range=100)
        lbl_cont = wx.StaticText(p, label="C&onteudo da pasta atual, do maior para o menor "
                                          "(Enter entra na pasta, Backspace volta):")
        self.lista = wx.ListBox(p)
        lbl_maiores = wx.StaticText(p, label="&Maiores arquivos encontrados:")
        self.lista_maiores = wx.ListBox(p)
        self.bt_entrar = wx.Button(p, label="En&trar")
        self.bt_voltar = wx.Button(p, label="&Voltar")
        self.bt_explorar = wx.Button(p, label="Abrir no E&xplorador")
        self.bt_lixeira = wx.Button(p, label="Enviar para a &Lixeira")
        bt_fechar = wx.Button(p, wx.ID_CANCEL, "&Fechar")
        self.bt_cancelar.Disable()

        s = wx.BoxSizer(wx.VERTICAL)
        s.Add(lbl_pasta, 0, wx.LEFT | wx.TOP, 8)
        l1 = wx.BoxSizer(wx.HORIZONTAL)
        l1.Add(self.pasta, 1, wx.RIGHT, 6)
        for b in (bt_escolher, self.bt_analisar, self.bt_cancelar):
            l1.Add(b, 0, wx.RIGHT, 6)
        s.Add(l1, 0, wx.EXPAND | wx.ALL, 8)
        s.Add(self.status, 0, wx.LEFT | wx.RIGHT, 8)
        s.Add(self.gauge, 0, wx.EXPAND | wx.ALL, 8)
        s.Add(lbl_cont, 0, wx.LEFT, 8)
        s.Add(self.lista, 2, wx.EXPAND | wx.ALL, 8)
        s.Add(lbl_maiores, 0, wx.LEFT, 8)
        s.Add(self.lista_maiores, 1, wx.EXPAND | wx.ALL, 8)
        l2 = wx.BoxSizer(wx.HORIZONTAL)
        for b in (self.bt_entrar, self.bt_voltar, self.bt_explorar, self.bt_lixeira, bt_fechar):
            l2.Add(b, 0, wx.RIGHT, 6)
        s.Add(l2, 0, wx.ALL, 8)
        p.SetSizer(s)

        bt_escolher.Bind(wx.EVT_BUTTON, self._escolher)
        self.bt_analisar.Bind(wx.EVT_BUTTON, self._analisar)
        self.bt_cancelar.Bind(wx.EVT_BUTTON, lambda e: self.cancelar.set())
        self.bt_entrar.Bind(wx.EVT_BUTTON, lambda e: self._entrar())
        self.bt_voltar.Bind(wx.EVT_BUTTON, lambda e: self._voltar())
        self.bt_explorar.Bind(wx.EVT_BUTTON, lambda e: self._explorar())
        self.bt_lixeira.Bind(wx.EVT_BUTTON, lambda e: self._lixeira())
        self.lista.Bind(wx.EVT_KEY_DOWN, self._tecla)
        self.lista.Bind(wx.EVT_LISTBOX_DCLICK, lambda e: self._entrar())
        self.lista.Bind(wx.EVT_SET_FOCUS, lambda e: (self._marcar_lista(self.lista), e.Skip()))
        self.lista_maiores.Bind(wx.EVT_SET_FOCUS,
                                lambda e: (self._marcar_lista(self.lista_maiores), e.Skip()))
        self.Bind(wx.EVT_CLOSE, self._fechar)
        bt_fechar.Bind(wx.EVT_BUTTON, lambda e: self.Close())
        self.bt_analisar.SetFocus()

    def _marcar_lista(self, lista):
        self.ultima_lista = lista

    def _escolher(self, evt):
        dlg = wx.DirDialog(self, "Escolha a pasta ou o disco", defaultPath=self.raiz)
        if dlg.ShowModal() == wx.ID_OK:
            self.raiz = dlg.GetPath()
            self.pasta.SetValue(self.raiz)
        dlg.Destroy()
        self.bt_analisar.SetFocus()

    def _analisar(self, evt=None):
        if self.trabalhando:
            return
        self.trabalhando = True
        self.cancelar.clear()
        self.bt_analisar.Disable()
        self.bt_cancelar.Enable()
        self.bt_cancelar.SetFocus()
        self.lista.Clear()
        self.lista_maiores.Clear()
        self.status.SetLabel("Analisando, aguarde...")
        threading.Thread(target=self._thread, args=(self.raiz,), daemon=True).start()

    def _thread(self, raiz):
        def prog(n, caminho):
            wx.CallAfter(self._progresso, n)
        topo, maiores = escanear_disco(raiz, self.cancelar.is_set, prog)
        wx.CallAfter(self._fim, topo, maiores)

    def _progresso(self, n):
        if self:
            self.gauge.Pulse()
            self.status.SetLabel("Analisando... %d arquivos lidos" % n)

    def _fim(self, topo, maiores):
        if not self:
            return
        self.trabalhando = False
        self.bt_analisar.Enable()
        self.bt_cancelar.Disable()
        self.gauge.SetValue(0)
        if topo is None:
            self.status.SetLabel("Análise cancelada.")
            self.bt_analisar.SetFocus()
            return
        self.topo = topo
        self.atual = topo
        self.maiores = maiores
        self._mostrar_maiores()
        self._mostrar(self.topo)
        aviso(self, "Análise concluída. %s ocupa %s." % (topo.caminho, m.fmt_tamanho(topo.tamanho)))
        self.lista.SetFocus()

    def _mostrar(self, no, selecionar=None):
        self.atual = no
        itens = [("pasta", f.nome, f.caminho, f.tamanho, f) for f in no.filhos]
        try:
            with os.scandir(no.caminho) as it:
                for e in it:
                    try:
                        st = e.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if not m.eh_link(st) and stat.S_ISREG(st.st_mode):
                        itens.append(("arquivo", e.name, e.path, st.st_size, None))
        except OSError:
            pass
        itens.sort(key=lambda x: x[3], reverse=True)
        self.itens = itens
        total = max(1, no.tamanho)
        rotulos = ["%s - %s - %s - %d%%" % (nome, tipo, m.fmt_tamanho(t), round(t * 100 / total))
                   for tipo, nome, cam, t, _ in itens]
        self.lista.Set(rotulos)
        self.status.SetLabel("Pasta atual: %s, %s" % (no.caminho, m.fmt_tamanho(no.tamanho)))
        if itens:
            idx = 0
            if selecionar:
                for i, it in enumerate(itens):
                    if it[2] == selecionar:
                        idx = i
                        break
            self.lista.SetSelection(idx)

    def _mostrar_maiores(self):
        self.maiores = [(t, c) for t, c in self.maiores if os.path.exists(c)]
        self.lista_maiores.Set(["%s - %s - %s" % (os.path.basename(c), m.fmt_tamanho(t), c)
                                for t, c in self.maiores])

    def _tecla(self, evt):
        k = evt.GetKeyCode()
        if k in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._entrar()
        elif k == wx.WXK_BACK:
            self._voltar()
        else:
            evt.Skip()

    def _entrar(self):
        i = self.lista.GetSelection()
        if i == wx.NOT_FOUND or not self.itens:
            return
        tipo, nome, cam, t, no = self.itens[i]
        if tipo == "pasta" and no:
            self._mostrar(no)
            self.lista.SetFocus()
        else:
            m.abrir_no_explorador(cam)

    def _voltar(self):
        if self.atual and self.atual.pai:
            vindo = self.atual.caminho
            self._mostrar(self.atual.pai, selecionar=vindo)
            self.lista.SetFocus()

    def _selecionado(self):
        if self.ultima_lista is self.lista_maiores:
            i = self.lista_maiores.GetSelection()
            if i != wx.NOT_FOUND and i < len(self.maiores):
                t, c = self.maiores[i]
                return "arquivo", c, t, None
        i = self.lista.GetSelection()
        if i != wx.NOT_FOUND and i < len(self.itens):
            tipo, nome, cam, t, no = self.itens[i]
            return tipo, cam, t, no
        return None

    def _explorar(self):
        sel = self._selecionado()
        if sel:
            m.abrir_no_explorador(sel[1])

    def _achar_no(self, caminho):
        """Acha o no da pasta que contém 'caminho' (ou o próprio no)."""
        if not self.topo:
            return None
        alvo = m.norm(caminho)
        no = self.topo
        while True:
            prox = None
            for f in no.filhos:
                fn = m.norm(f.caminho)
                if alvo == fn or alvo.startswith(fn + os.sep):
                    prox = f
                    break
            if not prox:
                return no
            no = prox
            if m.norm(no.caminho) == alvo:
                return no

    def _lixeira(self):
        sel = self._selecionado()
        if not sel:
            return
        tipo, cam, tam, no = sel
        motivo = m.motivo_bloqueio_lixeira(cam)
        if motivo:
            aviso(self, "Por segurança, este item não pode ser enviado para a Lixeira: %s." % motivo,
                  wx.ICON_WARNING)
            return
        if not perguntar(self, "Enviar para a Lixeira:\n%s\n(%s)\n\nVocê pode recuperar depois "
                               "pela Lixeira, enquanto ela não for esvaziada." % (cam, m.fmt_tamanho(tam)),
                         "&Sim, enviar"):
            return
        m.enviar_para_lixeira([cam], self.GetHandle())
        if os.path.exists(cam):
            aviso(self, "O item não foi enviado para a Lixeira (talvez esteja em uso).", wx.ICON_WARNING)
            return
        # atualiza os tamanhos
        no_item = self._achar_no(cam)
        if tipo == "pasta" and no_item and m.norm(no_item.caminho) == m.norm(cam):
            pai = no_item.pai
            if pai:
                pai.filhos = [f for f in pai.filhos if f is not no_item]
            n = pai
        else:
            n = no_item
        while n:
            n.tamanho = max(0, n.tamanho - tam)
            n = n.pai
        self._mostrar_maiores()
        self._mostrar(self.atual)
        self.status.SetLabel("Enviado para a Lixeira: %s, %s." % (os.path.basename(cam), m.fmt_tamanho(tam)))
        (self.ultima_lista or self.lista).SetFocus()

    def _fechar(self, evt):
        if self.trabalhando:
            self.cancelar.set()
            aviso(self, "Aguarde a análise ser cancelada e feche de novo.")
            if evt.CanVeto():
                evt.Veto()
                return
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Destroy()


# ======================================================================
# Arquivos duplicados
# ======================================================================

PASTAS_IGNORADAS = {".git", ".svn", ".hg", "node_modules", "__pycache__", ".venv", "venv",
                    "site-packages", "$recycle.bin", "system volume information", "appdata"}


def _resumo_hash(caminho, completo):
    h = hashlib.blake2b(digest_size=20)
    with open(caminho, "rb") as f:
        if not completo:
            h.update(f.read(64 * 1024))
        else:
            while True:
                bloco = f.read(1024 * 1024)
                if not bloco:
                    break
                h.update(bloco)
    return h.hexdigest()


def achar_duplicados(raiz, minimo, cancelado, progresso):
    bloqueadas = {m.norm(m.P[k]) for k in ("windows", "programfiles", "programfilesx86",
                                           "programdata", "local", "roaming") if m.P.get(k)}
    por_tamanho = defaultdict(list)
    pilha = [raiz]
    cont = 0
    while pilha:
        if cancelado():
            return None
        pasta = pilha.pop()
        try:
            with os.scandir(pasta) as it:
                entradas = list(it)
        except OSError:
            continue
        for e in entradas:
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if m.eh_link(st):
                continue
            attrs = getattr(st, "st_file_attributes", 0)
            if attrs & (m.FILE_ATTRIBUTE_HIDDEN | m.FILE_ATTRIBUTE_SYSTEM):
                continue
            if stat.S_ISDIR(st.st_mode):
                if e.name.lower() in PASTAS_IGNORADAS or m.norm(e.path) in bloqueadas:
                    continue
                pilha.append(e.path)
            elif st.st_size >= minimo and st.st_size > 0:
                por_tamanho[st.st_size].append((e.path, st.st_mtime))
                cont += 1
                if cont % 2000 == 0:
                    progresso("Procurando arquivos... %d lidos" % cont)

    candidatos = [(t, l) for t, l in por_tamanho.items() if len(l) > 1]
    grupos = []
    total = len(candidatos)
    for n, (tam, lista) in enumerate(candidatos):
        if cancelado():
            return None
        if n % 20 == 0:
            progresso("Comparando conteúdo... %d de %d" % (n, total))
        # ignora links fisicos (o mesmo arquivo com dois nomes)
        vistos = {}
        for c, mt in lista:
            try:
                s = os.stat(c)
                chave = (s.st_dev, s.st_ino) if s.st_ino else c
            except OSError:
                continue
            vistos.setdefault(chave, (c, mt))
        lista = list(vistos.values())
        if len(lista) < 2:
            continue
        # 1a passada: so o comeco do arquivo (rapido)
        parciais = defaultdict(list)
        for c, mt in lista:
            if cancelado():
                return None
            try:
                parciais[_resumo_hash(c, False)].append((c, mt))
            except OSError:
                continue
        # 2a passada: arquivo inteiro, so para quem empatou na 1a
        finais = defaultdict(list)
        for g in parciais.values():
            if len(g) < 2:
                continue
            for c, mt in g:
                if cancelado():
                    return None
                try:
                    finais[_resumo_hash(c, True)].append((c, mt))
                except OSError:
                    continue
        for g in finais.values():
            if len(g) > 1:
                g.sort(key=lambda x: x[1])          # mais antigo primeiro
                grupos.append({"tamanho": tam, "arquivos": [c for c, _ in g]})
    grupos.sort(key=lambda g: g["tamanho"] * (len(g["arquivos"]) - 1), reverse=True)
    return grupos


class DialogoDuplicados(wx.Dialog):
    def __init__(self, pai):
        super().__init__(pai, title="Arquivos duplicados", size=(720, 640))
        self.raiz = m.P.get("perfil") or "C:\\"
        self.grupos = []
        self.marcados = set()
        self.trabalhando = False
        self.cancelar = threading.Event()

        p = wx.Panel(self)
        info = wx.StaticText(p, label=(
            "Procura arquivos com conteúdo idêntico. Nada é apagado sozinho: você marca as "
            "cópias e elas vão para a Lixeira.\nPastas do Windows, de programas, AppData e de "
            "projetos (.git, node_modules, venv) são ignoradas."))
        lbl_pasta = wx.StaticText(p, label="Pasta a analisar:")
        self.pasta = wx.TextCtrl(p, value=self.raiz, style=wx.TE_READONLY)
        bt_escolher = wx.Button(p, label="&Escolher pasta...")
        lbl_min = wx.StaticText(p, label="Tamanho &mínimo em MB:")
        self.minimo = wx.SpinCtrl(p, min=0, max=100000, initial=1)
        self.bt_analisar = wx.Button(p, label="A&nalisar")
        self.bt_cancelar = wx.Button(p, label="&Cancelar")
        self.status = wx.StaticText(p, label="Escolha a pasta e Analisar.")
        self.gauge = wx.Gauge(p, range=100)
        lbl_g = wx.StaticText(p, label="&Grupos de duplicados (do que mais libera espaço para o menor):")
        self.lista_g = wx.ListBox(p)
        lbl_a = wx.StaticText(p, label="C&ópias do grupo selecionado (marcado = vai para a Lixeira):")
        self.lista_a = wx.CheckListBox(p)
        bt_auto = wx.Button(p, label="Marcar cópias e&xtras de todos os grupos")
        bt_nada = wx.Button(p, label="&Desmarcar tudo")
        bt_explorar = wx.Button(p, label="&Abrir no Explorador")
        self.bt_lixeira = wx.Button(p, label="Enviar marcados para a &Lixeira")
        bt_fechar = wx.Button(p, wx.ID_CANCEL, "&Fechar")
        self.bt_cancelar.Disable()

        s = wx.BoxSizer(wx.VERTICAL)
        s.Add(info, 0, wx.ALL, 8)
        s.Add(lbl_pasta, 0, wx.LEFT, 8)
        l1 = wx.BoxSizer(wx.HORIZONTAL)
        l1.Add(self.pasta, 1, wx.RIGHT, 6)
        l1.Add(bt_escolher, 0)
        s.Add(l1, 0, wx.EXPAND | wx.ALL, 8)
        l2 = wx.BoxSizer(wx.HORIZONTAL)
        l2.Add(lbl_min, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        l2.Add(self.minimo, 0, wx.RIGHT, 12)
        l2.Add(self.bt_analisar, 0, wx.RIGHT, 6)
        l2.Add(self.bt_cancelar, 0)
        s.Add(l2, 0, wx.ALL, 8)
        s.Add(self.status, 0, wx.LEFT | wx.RIGHT, 8)
        s.Add(self.gauge, 0, wx.EXPAND | wx.ALL, 8)
        s.Add(lbl_g, 0, wx.LEFT, 8)
        s.Add(self.lista_g, 1, wx.EXPAND | wx.ALL, 8)
        s.Add(lbl_a, 0, wx.LEFT, 8)
        s.Add(self.lista_a, 1, wx.EXPAND | wx.ALL, 8)
        l3 = wx.BoxSizer(wx.HORIZONTAL)
        for b in (bt_auto, bt_nada, bt_explorar, self.bt_lixeira, bt_fechar):
            l3.Add(b, 0, wx.RIGHT, 6)
        s.Add(l3, 0, wx.ALL, 8)
        p.SetSizer(s)

        bt_escolher.Bind(wx.EVT_BUTTON, self._escolher)
        self.bt_analisar.Bind(wx.EVT_BUTTON, self._analisar)
        self.bt_cancelar.Bind(wx.EVT_BUTTON, lambda e: self.cancelar.set())
        self.lista_g.Bind(wx.EVT_LISTBOX, lambda e: self._mostrar_grupo())
        self.lista_a.Bind(wx.EVT_CHECKLISTBOX, self._marcar)
        bt_auto.Bind(wx.EVT_BUTTON, self._auto)
        bt_nada.Bind(wx.EVT_BUTTON, self._nada)
        bt_explorar.Bind(wx.EVT_BUTTON, self._explorar)
        self.bt_lixeira.Bind(wx.EVT_BUTTON, self._lixeira)
        self.Bind(wx.EVT_CLOSE, self._fechar)
        bt_fechar.Bind(wx.EVT_BUTTON, lambda e: self.Close())
        self.bt_analisar.SetFocus()

    def _escolher(self, evt):
        dlg = wx.DirDialog(self, "Escolha a pasta", defaultPath=self.raiz)
        if dlg.ShowModal() == wx.ID_OK:
            self.raiz = dlg.GetPath()
            self.pasta.SetValue(self.raiz)
        dlg.Destroy()
        self.bt_analisar.SetFocus()

    def _analisar(self, evt=None):
        if self.trabalhando:
            return
        self.trabalhando = True
        self.cancelar.clear()
        self.bt_analisar.Disable()
        self.bt_cancelar.Enable()
        self.bt_cancelar.SetFocus()
        self.lista_g.Clear()
        self.lista_a.Clear()
        self.marcados.clear()
        minimo = self.minimo.GetValue() * 1024 * 1024
        threading.Thread(target=self._thread, args=(self.raiz, minimo), daemon=True).start()

    def _thread(self, raiz, minimo):
        def prog(txt):
            wx.CallAfter(self._progresso, txt)
        grupos = achar_duplicados(raiz, minimo, self.cancelar.is_set, prog)
        wx.CallAfter(self._fim, grupos)

    def _progresso(self, txt):
        if self:
            self.gauge.Pulse()
            self.status.SetLabel(txt)

    def _fim(self, grupos):
        if not self:
            return
        self.trabalhando = False
        self.bt_analisar.Enable()
        self.bt_cancelar.Disable()
        self.gauge.SetValue(0)
        if grupos is None:
            self.status.SetLabel("Análise cancelada.")
            self.bt_analisar.SetFocus()
            return
        self.grupos = grupos
        self._atualizar_grupos()
        extra = sum(g["tamanho"] * (len(g["arquivos"]) - 1) for g in grupos)
        msg = ("Encontrados %d grupo(s) de duplicados. Apagando as cópias extras daria para "
               "liberar %s." % (len(grupos), m.fmt_tamanho(extra))) if grupos else \
            "Nenhum arquivo duplicado encontrado."
        self.status.SetLabel(msg)
        aviso(self, msg)
        (self.lista_g if grupos else self.bt_analisar).SetFocus()

    def _rotulo_grupo(self, n, g):
        nome = os.path.basename(g["arquivos"][0])
        marc = sum(1 for a in g["arquivos"] if a in self.marcados)
        txt = "%s - %d cópias de %s cada" % (nome, len(g["arquivos"]), m.fmt_tamanho(g["tamanho"]))
        if marc:
            txt += " - %d marcada(s)" % marc
        return txt

    def _atualizar_grupos(self, sel=0):
        self.lista_g.Set([self._rotulo_grupo(n, g) for n, g in enumerate(self.grupos)])
        if self.grupos:
            self.lista_g.SetSelection(min(sel, len(self.grupos) - 1))
        self._mostrar_grupo()

    def _grupo_atual(self):
        i = self.lista_g.GetSelection()
        if i == wx.NOT_FOUND or i >= len(self.grupos):
            return None, None
        return i, self.grupos[i]

    def _mostrar_grupo(self):
        i, g = self._grupo_atual()
        if not g:
            self.lista_a.Clear()
            return
        self.lista_a.Set(g["arquivos"])
        for n, a in enumerate(g["arquivos"]):
            self.lista_a.Check(n, a in self.marcados)
        self.lista_a.SetSelection(0)

    def _marcar(self, evt):
        i, g = self._grupo_atual()
        if not g:
            return
        n = evt.GetSelection()
        a = g["arquivos"][n]
        if self.lista_a.IsChecked(n):
            self.marcados.add(a)
        else:
            self.marcados.discard(a)
        self.lista_g.SetString(i, self._rotulo_grupo(i, g))

    def _auto(self, evt):
        for g in self.grupos:
            for a in g["arquivos"][1:]:
                self.marcados.add(a)
            self.marcados.discard(g["arquivos"][0])
        i, _ = self._grupo_atual()
        self._atualizar_grupos(i or 0)
        aviso(self, "Marcadas as cópias extras. Em cada grupo ficou desmarcada a cópia mais "
                    "antiga. Confira antes de enviar para a Lixeira.")
        self.lista_g.SetFocus()

    def _nada(self, evt):
        self.marcados.clear()
        i, _ = self._grupo_atual()
        self._atualizar_grupos(i or 0)

    def _explorar(self, evt):
        i, g = self._grupo_atual()
        if g:
            n = self.lista_a.GetSelection()
            m.abrir_no_explorador(g["arquivos"][n if n != wx.NOT_FOUND else 0])

    def _lixeira(self, evt):
        if not self.marcados:
            aviso(self, "Nenhuma cópia marcada.")
            return
        for g in self.grupos:
            if all(a in self.marcados for a in g["arquivos"]):
                aviso(self, "Por segurança, não é permitido marcar todas as cópias de um grupo. "
                            "Desmarque pelo menos uma em: %s" % os.path.basename(g["arquivos"][0]),
                      wx.ICON_WARNING)
                return
        lista = sorted(self.marcados)
        bloqueados = [a for a in lista if m.motivo_bloqueio_lixeira(a)]
        if bloqueados:
            aviso(self, "Alguns arquivos ficam em local sem Lixeira ou protegido e foram "
                        "desmarcados:\n" + "\n".join(bloqueados[:10]), wx.ICON_WARNING)
            for a in bloqueados:
                self.marcados.discard(a)
            lista = sorted(self.marcados)
            if not lista:
                self._atualizar_grupos()
                return
        tam = 0
        for g in self.grupos:
            tam += g["tamanho"] * sum(1 for a in g["arquivos"] if a in self.marcados)
        if not perguntar(self, "Enviar %d arquivo(s) para a Lixeira, liberando %s?\n\nVocê pode "
                               "recuperar pela Lixeira enquanto ela não for esvaziada."
                         % (len(lista), m.fmt_tamanho(tam)), "&Sim, enviar"):
            return
        m.enviar_para_lixeira(lista, self.GetHandle())
        restantes = []
        for g in self.grupos:
            g["arquivos"] = [a for a in g["arquivos"] if os.path.exists(a)]
            if len(g["arquivos"]) > 1:
                restantes.append(g)
        nao_foram = [a for a in lista if os.path.exists(a)]
        self.marcados = set(nao_foram)
        self.grupos = restantes
        self._atualizar_grupos()
        msg = "%d arquivo(s) enviados para a Lixeira." % (len(lista) - len(nao_foram))
        if nao_foram:
            msg += " %d não puderam ser enviados (talvez em uso)." % len(nao_foram)
        self.status.SetLabel(msg)
        aviso(self, msg)
        self.lista_g.SetFocus()

    def _fechar(self, evt):
        if self.trabalhando:
            self.cancelar.set()
            aviso(self, "Aguarde a análise ser cancelada e feche de novo.")
            if evt.CanVeto():
                evt.Veto()
                return
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Destroy()


# ======================================================================
# Limpeza automatica agendada
# ======================================================================

TAREFA = "LS Cleaner - limpeza automática"
DIAS = [("Domingo", "SUN"), ("Segunda-feira", "MON"), ("Terça-feira", "TUE"),
        ("Quarta-feira", "WED"), ("Quinta-feira", "THU"), ("Sexta-feira", "FRI"),
        ("Sábado", "SAT")]


def _comando_auto():
    if m.COMPILADO:
        return '"%s" /auto' % sys.executable
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.isfile(pyw):
        exe = pyw
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ls_cleaner.py")
    return '"%s" "%s" /auto' % (exe, script)


def tarefa_existe():
    try:
        r = m.rodar(["schtasks", "/Query", "/TN", TAREFA], timeout=60)
        return r.returncode == 0
    except Exception:
        return False


class DialogoAgendar(wx.Dialog):
    def __init__(self, pai):
        super().__init__(pai, title="Limpeza automática agendada", size=(560, 400))
        p = wx.Panel(self)
        info = wx.StaticText(p, label=(
            "O Agendador de Tarefas do Windows abre o LS Cleaner no horário escolhido, limpa "
            "os itens marcados na janela principal sem mostrar janela e fecha.\nNada fica rodando "
            "em segundo plano. O resultado fica no arquivo registro.txt, em "
            "%APPDATA%\\LS Cleaner.\nPara incluir os itens que precisam de administrador, crie "
            "o agendamento no modo administrador."))
        self.estado = wx.StaticText(p, label="")
        lbl_freq = wx.StaticText(p, label="&Frequência:")
        self.freq = wx.Choice(p, choices=["Todo dia", "Toda semana", "Todo mês (dia 1)"])
        self.freq.SetSelection(1)
        lbl_dia = wx.StaticText(p, label="&Dia da semana:")
        self.dia = wx.Choice(p, choices=[d[0] for d in DIAS])
        self.dia.SetSelection(0)
        lbl_hora = wx.StaticText(p, label="&Horário (HH:MM):")
        self.hora = wx.TextCtrl(p, value="12:00")
        bt_criar = wx.Button(p, label="&Criar ou atualizar agendamento")
        bt_remover = wx.Button(p, label="&Remover agendamento")
        bt_fechar = wx.Button(p, wx.ID_CANCEL, "F&echar")

        s = wx.BoxSizer(wx.VERTICAL)
        s.Add(info, 0, wx.ALL, 8)
        s.Add(self.estado, 0, wx.ALL, 8)
        g = wx.FlexGridSizer(3, 2, 6, 6)
        g.Add(lbl_freq, 0, wx.ALIGN_CENTER_VERTICAL)
        g.Add(self.freq)
        g.Add(lbl_dia, 0, wx.ALIGN_CENTER_VERTICAL)
        g.Add(self.dia)
        g.Add(lbl_hora, 0, wx.ALIGN_CENTER_VERTICAL)
        g.Add(self.hora)
        s.Add(g, 0, wx.ALL, 8)
        l = wx.BoxSizer(wx.HORIZONTAL)
        for b in (bt_criar, bt_remover, bt_fechar):
            l.Add(b, 0, wx.RIGHT, 6)
        s.Add(l, 0, wx.ALL, 8)
        p.SetSizer(s)

        self.freq.Bind(wx.EVT_CHOICE, lambda e: self.dia.Enable(self.freq.GetSelection() == 1))
        bt_criar.Bind(wx.EVT_BUTTON, self._criar)
        bt_remover.Bind(wx.EVT_BUTTON, self._remover)
        self._atualizar_estado()
        self.freq.SetFocus()

    def _atualizar_estado(self):
        self.estado.SetLabel("Situação atual: " + ("existe um agendamento criado." if tarefa_existe()
                                                    else "nenhum agendamento."))

    def _criar(self, evt):
        hora = self.hora.GetValue().strip()
        mt = re.match(r"^(\d{1,2}):(\d{2})$", hora)
        if not mt or int(mt.group(1)) > 23 or int(mt.group(2)) > 59:
            aviso(self, "Digite o horário no formato HH:MM, por exemplo 12:30.", wx.ICON_WARNING)
            self.hora.SetFocus()
            return
        hora = "%02d:%s" % (int(mt.group(1)), mt.group(2))
        cmd = ["schtasks", "/Create", "/F", "/TN", TAREFA, "/TR", _comando_auto(), "/ST", hora]
        f = self.freq.GetSelection()
        if f == 0:
            cmd += ["/SC", "DAILY"]
        elif f == 1:
            cmd += ["/SC", "WEEKLY", "/D", DIAS[self.dia.GetSelection()][1]]
        else:
            cmd += ["/SC", "MONTHLY", "/D", "1"]
        if m.ADMIN:
            cmd += ["/RL", "HIGHEST"]
        try:
            r = m.rodar(cmd, timeout=60)
            ok = r.returncode == 0
            erro = r.stderr.decode("cp850", errors="ignore").strip()
        except Exception as e:
            ok, erro = False, str(e)
        self._atualizar_estado()
        if ok:
            aviso(self, "Agendamento criado." + ("" if m.ADMIN else
                  " Os itens que precisam de administrador serão pulados."))
        else:
            aviso(self, "Não foi possível criar o agendamento. %s" % erro, wx.ICON_ERROR)

    def _remover(self, evt):
        if not tarefa_existe():
            aviso(self, "Não existe agendamento para remover.")
            return
        r = m.rodar(["schtasks", "/Delete", "/F", "/TN", TAREFA], timeout=60)
        self._atualizar_estado()
        if r.returncode == 0:
            aviso(self, "Agendamento removido.")
        else:
            aviso(self, "Não foi possível remover. Se ele foi criado no modo administrador, "
                        "remova também no modo administrador.", wx.ICON_WARNING)


# ======================================================================
# Hibernacao
# ======================================================================

class DialogoHibernacao(wx.Dialog):
    ESTADO_CURTO = {"off": "desligada", "reduced": "modo reduzido", "full": "modo completo",
                    "on": "ligada"}

    def __init__(self, pai):
        super().__init__(pai, title="Arquivo de hibernação", size=(620, 460))
        p = wx.Panel(self)
        lbl = wx.StaticText(p, label="&Situação atual:")
        self.estado = wx.TextCtrl(p, style=wx.TE_MULTILINE | wx.TE_READONLY, size=(-1, 50))
        info = wx.StaticText(p, label=(
            "O Windows guarda um arquivo chamado hiberfil.sys, que pode ocupar vários gigas. Ele "
            "serve para a opção Hibernar e para a Inicialização Rápida do Windows.\n\n"
            "Desligar: apaga o arquivo e libera todo o espaço. A opção Hibernar e a "
            "Inicialização Rápida deixam de funcionar.\n"
            "Reduzir: deixa o arquivo bem menor e mantém a Inicialização Rápida. Só a opção "
            "Hibernar deixa de funcionar.\n"
            "Ligar completo: volta tudo ao normal.\n\n"
            "O botão da opção que já está em uso fica indisponível. Se você usa notebook e "
            "costuma hibernar, deixe ligado. Tudo pode ser desfeito depois. Usa o comando "
            "oficial do Windows (powercfg) e precisa do modo administrador."))
        info.Wrap(580)
        self.bt_off = wx.Button(p, label="&Desligar a hibernação")
        self.bt_red = wx.Button(p, label="&Reduzir o arquivo")
        self.bt_on = wx.Button(p, label="&Ligar completo")
        bt_fechar = wx.Button(p, wx.ID_CANCEL, "&Fechar")
        s = wx.BoxSizer(wx.VERTICAL)
        s.Add(lbl, 0, wx.LEFT | wx.TOP, 8)
        s.Add(self.estado, 0, wx.EXPAND | wx.ALL, 8)
        s.Add(info, 0, wx.ALL, 8)
        l = wx.BoxSizer(wx.HORIZONTAL)
        for b in (self.bt_off, self.bt_red, self.bt_on, bt_fechar):
            l.Add(b, 0, wx.RIGHT, 6)
        s.Add(l, 0, wx.ALL, 8)
        p.SetSizer(s)
        self.bt_off.Bind(wx.EVT_BUTTON, lambda e: self._aplicar("off"))
        self.bt_red.Bind(wx.EVT_BUTTON, lambda e: self._aplicar("reduced"))
        self.bt_on.Bind(wx.EVT_BUTTON, lambda e: self._aplicar("full"))
        texto = self._atualizar()
        self.estado.SetFocus()
        wx.CallLater(500, lambda: self and leitor.falar(texto))

    def _atualizar(self):
        estado, tam = m.estado_hibernacao()
        texto = m.texto_estado_hibernacao(estado, tam)
        if not m.ADMIN:
            texto += " Para alterar, reinicie o LS Cleaner como administrador."
        self.estado.SetValue(texto)
        self.SetTitle("Arquivo de hibernação - %s" % self.ESTADO_CURTO[estado])
        self.bt_off.Enable(m.ADMIN and estado != "off")
        self.bt_red.Enable(m.ADMIN and estado != "reduced")
        self.bt_on.Enable(m.ADMIN and estado != "full")
        return texto

    def _aplicar(self, modo):
        if modo == "off" and not perguntar(
                self, "Desligar a hibernação? A opção Hibernar e a Inicialização Rápida do "
                      "Windows deixam de funcionar. Você pode ligar de novo quando quiser.",
                "&Sim, desligar"):
            return
        antes = m.espaco_livre()
        with wx.BusyCursor():
            ok, msg = m.powercfg_hibernacao(modo)
        depois = m.espaco_livre()
        novo = self._atualizar()
        if ok:
            texto = {"off": "Hibernação desligada.", "reduced": "Arquivo de hibernação reduzido.",
                     "full": "Hibernação ligada no modo completo."}[modo]
            if depois > antes:
                texto += " Foram liberados cerca de %s." % m.fmt_tamanho(depois - antes)
            m.gravar_registro(["", "=== Hibernação em %s ===" % time.strftime("%d/%m/%Y %H:%M"),
                               texto])
            aviso(self, texto + "\n\nSituação atual: " + novo)
        else:
            aviso(self, "Não foi possível alterar a hibernação. %s" % msg, wx.ICON_ERROR)
        self.estado.SetFocus()


# ======================================================================
# Historico do Executar e mais usados do Iniciar
# ======================================================================

class DialogoHistoricoExecutar(wx.Dialog):
    ESTADO_CURTO = {"on": "ligado", "off": "desligado", "bloqueado": "bloqueado pela organização"}

    def __init__(self, pai):
        super().__init__(pai, title="Histórico do Executar", size=(620, 460))
        p = wx.Panel(self)
        lbl = wx.StaticText(p, label="&Situação atual:")
        self.estado = wx.TextCtrl(p, style=wx.TE_MULTILINE | wx.TE_READONLY, size=(-1, 60))
        info = wx.StaticText(p, label=(
            "O Windows guarda os comandos que você digita no Executar (Windows+R) e no "
            "endereço do Explorador de Arquivos, e usa isso para mostrar os aplicativos mais "
            "usados no menu Iniciar.\n\n"
            "Desligar: a lista de comandos é apagada e o Windows para de guardar comandos "
            "novos. O menu Iniciar deixa de mostrar os aplicativos mais usados.\n"
            "Ligar: o Windows volta a guardar os comandos e a mostrar os mais usados.\n\n"
            "É a mesma opção \"Melhorar o Iniciar e os resultados da pesquisa\" das "
            "Configurações do Windows, em Privacidade. O LS Cleaner muda só esse valor, só "
            "no seu usuário, e não precisa do modo administrador. Pode ser desfeito quando "
            "quiser."))
        info.Wrap(580)
        self.bt_off = wx.Button(p, label="&Desligar o histórico")
        self.bt_on = wx.Button(p, label="&Ligar o histórico")
        bt_fechar = wx.Button(p, wx.ID_CANCEL, "&Fechar")
        s = wx.BoxSizer(wx.VERTICAL)
        s.Add(lbl, 0, wx.LEFT | wx.TOP, 8)
        s.Add(self.estado, 0, wx.EXPAND | wx.ALL, 8)
        s.Add(info, 0, wx.ALL, 8)
        l = wx.BoxSizer(wx.HORIZONTAL)
        for b in (self.bt_off, self.bt_on, bt_fechar):
            l.Add(b, 0, wx.RIGHT, 6)
        s.Add(l, 0, wx.ALL, 8)
        p.SetSizer(s)
        self.bt_off.Bind(wx.EVT_BUTTON, lambda e: self._aplicar(False))
        self.bt_on.Bind(wx.EVT_BUTTON, lambda e: self._aplicar(True))
        texto = self._atualizar()
        self.estado.SetFocus()
        wx.CallLater(500, lambda: self and leitor.falar(texto))

    def _atualizar(self):
        estado = m.estado_rastreamento()
        texto = m.texto_estado_rastreamento(estado)
        self.estado.SetValue(texto)
        self.SetTitle("Histórico do Executar - %s" % self.ESTADO_CURTO[estado])
        self.bt_off.Enable(estado == "on")
        self.bt_on.Enable(estado == "off")
        return texto

    def _aplicar(self, ligar):
        if not ligar and not perguntar(
                self, "Desligar o histórico? A lista de comandos do Executar será apagada, e o "
                      "menu Iniciar deixa de mostrar os aplicativos mais usados. Você pode ligar "
                      "de novo quando quiser.", "&Sim, desligar"):
            return
        ok, msg = m.definir_rastreamento(ligar)
        novo = self._atualizar()
        if ok:
            texto = "Histórico ligado." if ligar else "Histórico desligado."
            m.gravar_registro(["", "=== Histórico do Executar em %s ===" %
                               time.strftime("%d/%m/%Y %H:%M"), texto])
            aviso(self, texto + "\n\nSituação atual: " + novo)
        else:
            aviso(self, "Não foi possível alterar o histórico. %s" % msg, wx.ICON_ERROR)
        self.estado.SetFocus()


# ======================================================================
# Armazenamento reservado
# ======================================================================

class DialogoArmazenamentoReservado(wx.Dialog):
    ESTADO_CURTO = {"on": "ligado", "off": "desligado", "sem_admin": "precisa de administrador",
                    "sem_suporte": "não disponível", "erro": "não foi possível ler"}

    def __init__(self, pai):
        super().__init__(pai, title="Armazenamento reservado", size=(620, 460))
        self.ocupado = False
        p = wx.Panel(self)
        lbl = wx.StaticText(p, label="&Situação atual:")
        self.estado = wx.TextCtrl(p, style=wx.TE_MULTILINE | wx.TE_READONLY, size=(-1, 50))
        info = wx.StaticText(p, label=(
            "O Windows separa uma parte do disco, geralmente uns 7 gigas, só para as "
            "atualizações, para que elas não falhem por falta de espaço.\n\n"
            "Desligar: esse espaço volta para o seu uso. As atualizações passam a usar o "
            "espaço livre normal. Se o disco ficar quase cheio, uma atualização pode falhar; "
            "nesse caso, libere espaço ou ligue de novo.\n"
            "Ligar: o Windows volta a separar o espaço.\n\n"
            "Se o Windows estiver instalando uma atualização, ele não deixa desligar; espere "
            "terminar e tente de novo. A escolha continua valendo depois das atualizações do "
            "Windows. Tudo pode ser desfeito. Usa o comando oficial do Windows (DISM) e "
            "precisa do modo administrador."))
        info.Wrap(580)
        self.bt_off = wx.Button(p, label="&Desligar o armazenamento reservado")
        self.bt_on = wx.Button(p, label="&Ligar o armazenamento reservado")
        self.bt_fechar = wx.Button(p, wx.ID_CANCEL, "&Fechar")
        s = wx.BoxSizer(wx.VERTICAL)
        s.Add(lbl, 0, wx.LEFT | wx.TOP, 8)
        s.Add(self.estado, 0, wx.EXPAND | wx.ALL, 8)
        s.Add(info, 0, wx.ALL, 8)
        l = wx.BoxSizer(wx.HORIZONTAL)
        for b in (self.bt_off, self.bt_on, self.bt_fechar):
            l.Add(b, 0, wx.RIGHT, 6)
        s.Add(l, 0, wx.ALL, 8)
        p.SetSizer(s)
        self.bt_off.Bind(wx.EVT_BUTTON, lambda e: self._aplicar(False))
        self.bt_on.Bind(wx.EVT_BUTTON, lambda e: self._aplicar(True))
        self.Bind(wx.EVT_CLOSE, self._ao_fechar)
        self.Bind(wx.EVT_BUTTON, self._ao_fechar, id=wx.ID_CANCEL)
        self.bt_off.Disable()
        self.bt_on.Disable()
        self.estado.SetValue("Verificando a situação, aguarde...")
        self.estado.SetFocus()
        self._ler(falar=True)

    def _ao_fechar(self, evt):
        if self.ocupado:
            leitor.falar("Aguarde, o Windows ainda está terminando.")
            return
        self.EndModal(wx.ID_CANCEL)

    def _ler(self, falar=False, depois=None):
        self.ocupado = True

        def trabalho():
            estado, detalhe = m.estado_armazenamento_reservado()
            wx.CallAfter(self._mostrar, estado, detalhe, falar, depois)
        threading.Thread(target=trabalho, daemon=True).start()

    def _mostrar(self, estado, detalhe, falar, depois):
        if not self:
            return
        self.ocupado = False
        self.bt_fechar.Enable()
        texto = m.texto_estado_reservado(estado, detalhe)
        self.estado.SetValue(texto)
        self.SetTitle("Armazenamento reservado - %s" % self.ESTADO_CURTO[estado])
        self.bt_off.Enable(estado == "on")
        self.bt_on.Enable(estado == "off")
        if depois:
            depois(texto)
        elif falar:
            leitor.falar(texto)

    def _aplicar(self, ligar):
        if self.ocupado:
            return
        if not ligar and not perguntar(
                self, "Desligar o armazenamento reservado? O espaço volta para o seu uso e as "
                      "atualizações passam a usar o espaço livre normal do disco. Você pode "
                      "ligar de novo quando quiser.", "&Sim, desligar"):
            return
        self.ocupado = True
        self.bt_off.Disable()
        self.bt_on.Disable()
        self.bt_fechar.Disable()
        self.estado.SetValue("Aguarde, o Windows está aplicando a mudança...")
        self.estado.SetFocus()
        leitor.falar("Aguarde, o Windows está aplicando a mudança.")

        def trabalho():
            antes = m.espaco_livre()
            ok, msg = m.definir_armazenamento_reservado(ligar)
            depois = m.espaco_livre()
            wx.CallAfter(self._aplicado, ligar, ok, msg, antes, depois)
        threading.Thread(target=trabalho, daemon=True).start()

    def _aplicado(self, ligar, ok, msg, antes, depois):
        if not self:
            return
        if not ok:
            self.ocupado = False
            self.bt_fechar.Enable()
            aviso(self, "Não foi possível alterar o armazenamento reservado. %s" % msg,
                  wx.ICON_ERROR)
            self._ler()
            return
        texto = ("Armazenamento reservado ligado." if ligar
                 else "Armazenamento reservado desligado.")
        if not ligar:
            if depois - antes > 100 * 1024 * 1024:
                texto += " Foram liberados cerca de %s." % m.fmt_tamanho(depois - antes)
            else:
                texto += (" O espaço pode aparecer só depois de reiniciar o computador "
                          "(às vezes, depois de duas reinicializações).")
        m.gravar_registro(["", "=== Armazenamento reservado em %s ===" %
                           time.strftime("%d/%m/%Y %H:%M"), texto])

        def mostrar_fim(novo):
            aviso(self, texto + "\n\nSituação atual: " + novo)
            self.estado.SetFocus()
        self._ler(depois=mostrar_fim)


# ======================================================================
# Criptografia do disco (BitLocker)
# ======================================================================

class DialogoBitLocker(wx.Dialog):
    def __init__(self, pai):
        super().__init__(pai, title="Criptografia do disco (BitLocker)", size=(680, 540))
        self.ocupado = False
        self.unidades = []
        p = wx.Panel(self)
        # A ordem do Tab segue a ordem de criacao dos controles.
        lbl = wx.StaticText(p, label="&Unidades e situação:")
        self.lista = wx.ListBox(p, size=(-1, 90))
        lbl_info = wx.StaticText(p, label="&Explicação:")
        self.info = wx.TextCtrl(p, style=wx.TE_MULTILINE | wx.TE_READONLY, size=(-1, 210), value=(
            "O BitLocker embaralha o disco para que ninguém leia os seus arquivos se o "
            "computador for roubado. No Windows Home ele se chama Criptografia do "
            "dispositivo. Em muitos computadores ele já vem ligado.\n\n"
            "Salvar a chave de recuperação: grava num arquivo de texto a chave de 48 números. "
            "O Windows pode pedir essa chave ao ligar, por exemplo depois de uma mudança na "
            "BIOS ou nas peças. Sem ela, os arquivos se perdem. Guarde uma cópia fora deste "
            "computador.\n\n"
            "Desligar: o disco volta ao normal e nenhum arquivo é apagado. Pode demorar horas. "
            "Você pode fechar o LS Cleaner, usar e até desligar o computador, que o Windows "
            "continua depois. Sem a criptografia, quem pegar o computador consegue ler os "
            "arquivos.\n\n"
            "Ligar: o LS Cleaner só abre a tela oficial do Windows, que cuida de guardar a "
            "chave. No Windows Home, se o computador não for compatível, essa opção não "
            "aparece nas Configurações.\n\n"
            "Se o computador for da empresa ou da escola, fale antes com o responsável pela "
            "informática. Esta ferramenta precisa do modo administrador."))
        self.bt_chave = wx.Button(p, label="&Salvar a chave de recuperação...")
        self.bt_off = wx.Button(p, label="&Desligar a criptografia")
        self.bt_on = wx.Button(p, label="&Ligar (abre a tela do Windows)")
        self.bt_atualizar = wx.Button(p, label="&Atualizar a situação")
        self.bt_fechar = wx.Button(p, wx.ID_CANCEL, "&Fechar")
        s = wx.BoxSizer(wx.VERTICAL)
        s.Add(lbl, 0, wx.LEFT | wx.TOP, 8)
        s.Add(self.lista, 0, wx.EXPAND | wx.ALL, 8)
        s.Add(lbl_info, 0, wx.LEFT, 8)
        s.Add(self.info, 1, wx.EXPAND | wx.ALL, 8)
        l1 = wx.BoxSizer(wx.HORIZONTAL)
        for b in (self.bt_chave, self.bt_off, self.bt_on):
            l1.Add(b, 0, wx.RIGHT, 6)
        s.Add(l1, 0, wx.LEFT | wx.BOTTOM, 8)
        l2 = wx.BoxSizer(wx.HORIZONTAL)
        for b in (self.bt_atualizar, self.bt_fechar):
            l2.Add(b, 0, wx.RIGHT, 6)
        s.Add(l2, 0, wx.LEFT | wx.BOTTOM, 8)
        p.SetSizer(s)
        self.lista.Bind(wx.EVT_LISTBOX, lambda e: self._botoes())
        self.bt_chave.Bind(wx.EVT_BUTTON, self._salvar_chave)
        self.bt_off.Bind(wx.EVT_BUTTON, self._desligar)
        self.bt_on.Bind(wx.EVT_BUTTON, self._ligar)
        self.bt_atualizar.Bind(wx.EVT_BUTTON, lambda e: self._ler())
        self.Bind(wx.EVT_CLOSE, self._ao_fechar)
        self.Bind(wx.EVT_BUTTON, self._ao_fechar, id=wx.ID_CANCEL)
        self.lista.SetFocus()
        self._ler()

    def _ao_fechar(self, evt):
        if self.ocupado:
            leitor.falar("Aguarde, o Windows ainda está respondendo.")
            return
        self.EndModal(wx.ID_CANCEL)

    def _atual(self):
        i = self.lista.GetSelection()
        return self.unidades[i] if 0 <= i < len(self.unidades) else None

    def _botoes(self):
        u = None if self.ocupado else self._atual()
        self.bt_chave.Enable(bool(u and u.pode_salvar_chave()))
        self.bt_off.Enable(bool(u and u.pode_desligar()))
        self.bt_on.Enable(bool(u and u.pode_ligar()))
        self.bt_atualizar.Enable(not self.ocupado)

    def _executar(self, func, ao_fim):
        """Roda func fora da janela e entrega o resultado em ao_fim."""
        self.ocupado = True
        # o foco sai do botao antes de ele ser desativado
        self.lista.SetFocus()
        self._botoes()

        def trabalho():
            r = func()
            wx.CallAfter(fim, r)

        def fim(r):
            if not self:
                return
            self.ocupado = False
            self._botoes()
            ao_fim(r)
        threading.Thread(target=trabalho, daemon=True).start()

    def _ler(self, depois=None):
        u = self._atual()
        letra = u.letra if u else None
        if not self.lista.GetCount():
            self.lista.Set(["Verificando a situação, aguarde..."])
            self.lista.SetSelection(0)

        def ao_fim(r):
            estado, self.unidades, detalhe = r
            if estado == "ok":
                textos = [x.texto() for x in self.unidades]
            else:
                textos = [m.texto_estado_bitlocker(estado, detalhe)]
            self.lista.Set(textos)
            sel = next((i for i, x in enumerate(self.unidades) if x.letra == letra), 0)
            self.lista.SetSelection(sel)
            self._botoes()
            if depois:
                depois(textos[sel])
            else:
                leitor.falar(". ".join(textos))
        self._executar(m.estado_bitlocker, ao_fim)

    # --- desligar -----------------------------------------------------

    def _desligar(self, evt):
        u = self._atual()
        if not u or self.ocupado:
            return
        if not perguntar(
                self, "Desligar a criptografia da unidade %s?\n\nNenhum arquivo é apagado, mas "
                      "quem pegar o computador vai conseguir ler o disco. Pode demorar horas; o "
                      "Windows trabalha sozinho e você pode continuar usando o computador.\n\n"
                      "Se o computador for da empresa ou da escola, fale antes com o "
                      "responsável." % u.letra[0], "&Sim, desligar"):
            return
        letra = u.letra
        leitor.falar("Aguarde, enviando o pedido ao Windows.")
        self._executar(lambda: m.desligar_bitlocker(letra),
                       lambda r: self._desligado(letra, r))

    def _desligado(self, letra, r):
        ok, msg = r
        if not ok:
            aviso(self, "Não foi possível desligar a criptografia da unidade %s. %s" %
                  (letra[0], msg), wx.ICON_ERROR)
            self._ler()
            return
        texto = "O Windows começou a desligar a criptografia da unidade %s." % letra[0]
        m.gravar_registro(["", "=== BitLocker em %s ===" % time.strftime("%d/%m/%Y %H:%M"),
                           texto])
        self._ler(depois=lambda atual: aviso(
            self, texto + " Você já pode fechar o LS Cleaner. Para acompanhar, abra esta "
                          "janela e use Atualizar a situação.\n\n" + atual))

    # --- ligar --------------------------------------------------------

    def _ligar(self, evt):
        leitor.falar("Abrindo a tela do Windows.")
        if not m.abrir_tela_bitlocker():
            aviso(self, "Não foi possível abrir a tela do Windows. Procure por BitLocker, ou "
                        "por Criptografia do dispositivo, no menu Iniciar.", wx.ICON_ERROR)

    # --- chave --------------------------------------------------------

    def _salvar_chave(self, evt):
        u = self._atual()
        if not u or self.ocupado:
            return
        letra = u.letra
        leitor.falar("Aguarde, lendo a chave.")
        self._executar(lambda: m.chaves_bitlocker(letra),
                       lambda r: self._chave_lida(letra, r))

    def _chave_lida(self, letra, r):
        chaves, erro = r
        if erro:
            aviso(self, "Não foi possível ler a chave da unidade %s. %s" % (letra[0], erro),
                  wx.ICON_ERROR)
            return
        if not chaves:
            aviso(self, "A unidade %s ainda não tem uma chave de recuperação de 48 números. "
                        "Isso acontece quando a criptografia não foi ativada até o fim. Use o "
                        "botão Ligar para abrir a tela do Windows, que cria a chave." % letra[0])
            return
        caminho = self._escolher_arquivo(letra)
        if not caminho:
            return
        texto = m.texto_arquivo_chave(letra, chaves, os.environ.get("COMPUTERNAME", ""),
                                      time.strftime("%d/%m/%Y %H:%M"))
        try:
            m.salvar_chave_bitlocker(caminho, texto)
        except OSError as e:
            aviso(self, "A chave NÃO foi salva: %s." % e, wx.ICON_ERROR)
            return
        m.gravar_registro(["", "=== BitLocker em %s ===" % time.strftime("%d/%m/%Y %H:%M"),
                           "Chave de recuperação da unidade %s salva em arquivo." % letra[0]])
        aviso(self, "Chave de recuperação da unidade %s salva em:\n%s\n\nGuarde uma cópia fora "
                    "deste computador, e não mostre para quem você não confia." %
              (letra[0], caminho))

    def _escolher_arquivo(self, letra):
        nome = "Chave BitLocker %s %s.txt" % (letra[0], os.environ.get("COMPUTERNAME", ""))
        while True:
            dlg = wx.FileDialog(self, "Salvar a chave de recuperação", defaultFile=nome,
                                wildcard="Arquivo de texto (*.txt)|*.txt",
                                style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT)
            r = dlg.ShowModal()
            caminho = dlg.GetPath()
            dlg.Destroy()
            if r != wx.ID_OK:
                return None
            destino = os.path.splitdrive(os.path.realpath(caminho))[0].upper()
            if not any(x.letra == destino and x.criptografada() for x in self.unidades):
                return caminho
            if perguntar(self, "Atenção: a unidade %s também está criptografada. Se o Windows "
                               "pedir a chave ao ligar, você não vai conseguir abrir este "
                               "arquivo. O melhor é salvar num pen drive.\n\nSalvar aqui mesmo "
                               "assim? Só faça isso se for copiar o arquivo para outro lugar "
                               "depois." % destino[0], "&Sim, salvar aqui", "&Não, escolher outro"):
                return caminho


# ======================================================================
# Sobre
# ======================================================================

class DialogoSobre(wx.Dialog):
    def __init__(self, pai):
        super().__init__(pai, title="Sobre o %s" % m.APP_NOME, size=(560, 360))
        p = wx.Panel(self)
        texto = (
            "%s, versão %s.\n"
            "Desenvolvido por %s.\n\n"
            "Limpador de disco seguro, gratuito, sem propaganda e acessível para leitores "
            "de tela. Não faz limpeza do registro do Windows e, sempre que existe, usa as "
            "ferramentas oficiais do próprio Windows.\n\n"
            "O código é aberto, sob a licença GPL versão 3.\n\n"
            "Página do programa: %s\n"
            "Colabore com o desenvolvedor: %s"
        ) % (m.APP_NOME, m.APP_VERSAO, m.APP_AUTOR, m.URL_PROGRAMA, m.URL_COLABORE)
        lbl = wx.StaticText(p, label="&Sobre:")
        self.info = wx.TextCtrl(p, value=texto, style=wx.TE_MULTILINE | wx.TE_READONLY,
                                size=(-1, 220))
        bt_pagina = wx.Button(p, label="Abrir a &página do programa")
        bt_fechar = wx.Button(p, wx.ID_CANCEL, "&Fechar")
        s = wx.BoxSizer(wx.VERTICAL)
        s.Add(lbl, 0, wx.LEFT | wx.TOP, 8)
        s.Add(self.info, 1, wx.EXPAND | wx.ALL, 8)
        l = wx.BoxSizer(wx.HORIZONTAL)
        l.Add(bt_pagina, 0, wx.RIGHT, 6)
        l.Add(bt_fechar, 0)
        s.Add(l, 0, wx.ALL, 8)
        p.SetSizer(s)
        bt_pagina.Bind(wx.EVT_BUTTON, self._abrir_pagina)
        self.info.SetFocus()

    def _abrir_pagina(self, evt):
        if not wx.LaunchDefaultBrowser(m.URL_PROGRAMA):
            aviso(self, "Não foi possível abrir o navegador. O endereço é:\n" + m.URL_PROGRAMA)
