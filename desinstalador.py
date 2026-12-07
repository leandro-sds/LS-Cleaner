# -*- coding: utf-8 -*-
"""Janelas do desinstalador do LS Cleaner (acessiveis com NVDA e JAWS)."""

import os
import datetime
import threading

import wx

import motor as m
import desinstalador_motor as dm
import leitor


def aviso(pai, texto, icone=wx.ICON_INFORMATION):
    wx.MessageBox(texto, "%s - Desinstalar programas" % m.APP_NOME, wx.OK | icone, pai)


def perguntar(pai, texto, sim="&Sim", nao="&Não"):
    dlg = wx.MessageDialog(pai, texto, "%s - Desinstalar programas" % m.APP_NOME,
                           wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING)
    dlg.SetYesNoLabels(sim, nao)
    r = dlg.ShowModal()
    dlg.Destroy()
    return r == wx.ID_YES


# ======================================================================
# Janela principal do desinstalador
# ======================================================================

class DialogoDesinstalador(wx.Dialog):
    def __init__(self, pai):
        super().__init__(pai, title="Desinstalar programas", size=(780, 680),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.todos = {"programa": [], "app": []}
        self.visiveis = []
        self.marcados = set()          # chaves dos itens marcados para desinstalar
        self.trabalhando = False
        self.fala_busca = None
        self.fila = []
        self.feitos = []               # (item, removido?)
        self.estado_ponto = "não criado"

        p = wx.Panel(self)
        info_txt = ("Marque com Espaço um ou mais programas e use o botão Desinstalar (ou a tecla "
                    "Delete). Se nada estiver marcado, é desinstalado o programa selecionado. O LS "
                    "Cleaner usa o desinstalador oficial de cada programa, um de cada vez, e no "
                    "final mostra os restos encontrados para você escolher o que remover.")
        if not m.ADMIN:
            info_txt += ("\nDica: no modo administrador dá para criar ponto de restauração e "
                         "remover restos de todos os usuários.")
        info = wx.StaticText(p, label=info_txt)
        info.Wrap(740)
        lbl_mostrar = wx.StaticText(p, label="&Mostrar:")
        self.mostrar = wx.Choice(p, choices=["Programas instalados",
                                             "Aplicativos do Windows e da Microsoft Store"])
        self.mostrar.SetSelection(0)
        lbl_busca = wx.StaticText(p, label="&Procurar pelo nome:")
        self.busca = wx.TextCtrl(p)
        lbl_lista = wx.StaticText(p, label="&Lista (Espaço marca, Delete desinstala):")
        self.lista = wx.CheckListBox(p)
        self.contagem = wx.StaticText(p, label="Carregando a lista...")
        lbl_det = wx.StaticText(p, label="D&etalhes do item selecionado:")
        self.det = wx.TextCtrl(p, style=wx.TE_MULTILINE | wx.TE_READONLY, size=(-1, 110))
        self.ponto = wx.CheckBox(p, label="Criar ponto de &restauração antes de desinstalar")
        self.ponto.SetValue(m.ADMIN)
        self.ponto.Enable(m.ADMIN)
        self.silencioso = wx.CheckBox(p, label="Desinstalação s&ilenciosa quando o programa permitir")
        self.bt_desinst = wx.Button(p, label="&Desinstalar")
        self.bt_nada = wx.Button(p, label="Desmarcar &tudo")
        self.bt_atual = wx.Button(p, label="A&tualizar lista")
        self.bt_copias = wx.Button(p, label="Abrir as cópias do re&gistro")
        bt_fechar = wx.Button(p, wx.ID_CANCEL, "&Fechar")
        self.status = wx.StaticText(p, label="")

        s = wx.BoxSizer(wx.VERTICAL)
        s.Add(info, 0, wx.ALL, 8)
        g = wx.FlexGridSizer(2, 2, 6, 6)
        g.AddGrowableCol(1)
        g.Add(lbl_mostrar, 0, wx.ALIGN_CENTER_VERTICAL)
        g.Add(self.mostrar, 0, wx.EXPAND)
        g.Add(lbl_busca, 0, wx.ALIGN_CENTER_VERTICAL)
        g.Add(self.busca, 0, wx.EXPAND)
        s.Add(g, 0, wx.EXPAND | wx.ALL, 8)
        s.Add(lbl_lista, 0, wx.LEFT, 8)
        s.Add(self.lista, 1, wx.EXPAND | wx.ALL, 8)
        s.Add(self.contagem, 0, wx.LEFT | wx.BOTTOM, 8)
        s.Add(lbl_det, 0, wx.LEFT, 8)
        s.Add(self.det, 0, wx.EXPAND | wx.ALL, 8)
        s.Add(self.ponto, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        s.Add(self.silencioso, 0, wx.ALL, 8)
        l = wx.BoxSizer(wx.HORIZONTAL)
        for b in (self.bt_desinst, self.bt_nada, self.bt_atual, self.bt_copias, bt_fechar):
            l.Add(b, 0, wx.RIGHT, 6)
        s.Add(l, 0, wx.ALL, 8)
        s.Add(self.status, 0, wx.ALL, 8)
        p.SetSizer(s)

        self.mostrar.Bind(wx.EVT_CHOICE, lambda e: self._filtrar(falar=True))
        self.busca.Bind(wx.EVT_TEXT, self._ao_digitar)
        self.lista.Bind(wx.EVT_LISTBOX, lambda e: self._mostrar_detalhes())
        self.lista.Bind(wx.EVT_CHECKLISTBOX, self._ao_marcar)
        self.lista.Bind(wx.EVT_KEY_DOWN, self._tecla)
        self.bt_desinst.Bind(wx.EVT_BUTTON, lambda e: self._desinstalar())
        self.bt_nada.Bind(wx.EVT_BUTTON, self._desmarcar_tudo)
        self.bt_atual.Bind(wx.EVT_BUTTON, lambda e: self._carregar())
        self.bt_copias.Bind(wx.EVT_BUTTON, self._abrir_copias)
        self.Bind(wx.EVT_CLOSE, self._fechar)
        bt_fechar.Bind(wx.EVT_BUTTON, lambda e: self.Close())

        self._carregar()

    # --- lista -----------------------------------------------------------

    @staticmethod
    def _chave(p):
        if p["tipo"] == "app":
            return "app|" + p["familia"]
        return "%s|%s|%s" % (p["raiz"], p["vista"], p["chave"].lower())

    def _ocupado(self, sim, texto=""):
        self.trabalhando = sim
        for c in (self.bt_desinst, self.bt_nada, self.bt_atual, self.mostrar, self.busca,
                  self.lista, self.silencioso):
            c.Enable(not sim)
        self.ponto.Enable(not sim and m.ADMIN)
        self.status.SetLabel(texto)
        if texto:
            leitor.falar(texto)

    def _carregar(self):
        if self.trabalhando:
            return
        self._ocupado(True, "Carregando a lista de programas e aplicativos, aguarde.")
        self.lista.Clear()

        def trabalho():
            progs = dm.listar_programas()
            apps = dm.listar_apps()
            wx.CallAfter(self._carregado, progs, apps)
        threading.Thread(target=trabalho, daemon=True).start()

    def _carregado(self, progs, apps):
        if not self:
            return
        self.todos = {"programa": progs, "app": apps}
        existentes = {self._chave(x) for x in progs + apps}
        self.marcados &= existentes
        self._ocupado(False)
        self._filtrar(falar=True)
        self.lista.SetFocus()

    def _tipo_atual(self):
        return "programa" if self.mostrar.GetSelection() == 0 else "app"

    def _rotulo(self, p):
        partes = [p["nome"]]
        if p.get("fabricante"):
            partes.append(p["fabricante"])
        if p.get("versao"):
            partes.append("versão %s" % p["versao"])
        if p.get("tamanho"):
            partes.append(m.fmt_tamanho(p["tamanho"]))
        return " - ".join(partes)

    def _texto_contagem(self):
        tipo = "programa(s)" if self._tipo_atual() == "programa" else "aplicativo(s)"
        txt = "%d %s na lista." % (len(self.visiveis), tipo)
        if self.marcados:
            txt += " %d marcado(s) para desinstalar." % len(self.marcados)
        return txt

    def _filtrar(self, falar=False):
        termo = dm._sem_acentos(self.busca.GetValue().strip().lower())
        itens = self.todos[self._tipo_atual()]
        if termo:
            itens = [p for p in itens if termo in dm._sem_acentos(
                (p["nome"] + " " + p.get("fabricante", "")).lower())]
        self.visiveis = itens
        self.lista.Set([self._rotulo(p) for p in itens])
        for n, p in enumerate(itens):
            if self._chave(p) in self.marcados:
                self.lista.Check(n, True)
        self.contagem.SetLabel(self._texto_contagem())
        if itens:
            self.lista.SetSelection(0)
        self._mostrar_detalhes()
        if falar:
            leitor.falar(self.contagem.GetLabel())

    def _ao_digitar(self, evt):
        self._filtrar()
        if self.fala_busca:
            self.fala_busca.Stop()
        self.fala_busca = wx.CallLater(800, lambda: self and leitor.falar(self.contagem.GetLabel()))

    def _ao_marcar(self, evt):
        n = evt.GetSelection()
        if 0 <= n < len(self.visiveis):
            p = self.visiveis[n]
            k = self._chave(p)
            if self.lista.IsChecked(n):
                motivo = dm.bloqueio(p) if p["tipo"] == "programa" else None
                if motivo:
                    self.lista.Check(n, False)
                    aviso(self, "Não é possível marcar: %s" % motivo, wx.ICON_WARNING)
                    return
                self.marcados.add(k)
            else:
                self.marcados.discard(k)
        self.contagem.SetLabel(self._texto_contagem())

    def _desmarcar_tudo(self, evt=None):
        self.marcados.clear()
        for n in range(len(self.visiveis)):
            self.lista.Check(n, False)
        self.contagem.SetLabel(self._texto_contagem())
        leitor.falar("Tudo desmarcado.")
        self.lista.SetFocus()

    def _selecionado(self):
        i = self.lista.GetSelection()
        if i == wx.NOT_FOUND or i >= len(self.visiveis):
            return None
        return self.visiveis[i]

    def _mostrar_detalhes(self):
        p = self._selecionado()
        if not p:
            self.det.SetValue("Nenhum item selecionado.")
            return
        linhas = ["Nome: %s" % p["nome"]]
        if p.get("fabricante"):
            linhas.append("Fabricante: %s" % p["fabricante"])
        if p.get("versao"):
            linhas.append("Versão: %s" % p["versao"])
        if p["tipo"] == "programa":
            if p.get("tamanho"):
                linhas.append("Tamanho informado: %s" % m.fmt_tamanho(p["tamanho"]))
            if dm.data_br(p.get("data")):
                linhas.append("Instalado em: %s" % dm.data_br(p["data"]))
            linhas.append("Instalado para: %s" % p["origem"])
            if p.get("local"):
                linhas.append("Pasta: %s" % p["local"])
            exe, args = dm.comando_desinstalar(p)
            linhas.append("Desinstalador: %s" % (("%s %s" % (exe, args)).strip() if exe
                                                 else "não encontrado (%s)" % args))
            linhas.append("Modo silencioso: %s" % ("sim, informado pelo programa"
                                                   if dm.tem_modo_silencioso(p) else "não tem"))
            if dm.bloqueio(p):
                linhas.append("Não pode ser desinstalado aqui: %s" % dm.bloqueio(p))
            elif dm.cautela(p):
                linhas.append(dm.cautela(p))
        else:
            linhas.append("Identificação: %s" % p["id"])
            linhas.append("Remoção só para o seu usuário; pode ser reinstalado pela Loja.")
            if dm.cautela_app(p):
                linhas.append(dm.cautela_app(p))
        self.det.SetValue("\n".join(linhas))

    def _tecla(self, evt):
        if evt.GetKeyCode() in (wx.WXK_DELETE, wx.WXK_NUMPAD_DELETE):
            self._desinstalar()
        elif evt.GetKeyCode() == wx.WXK_F5:
            self._carregar()
        else:
            evt.Skip()

    def _abrir_copias(self, evt):
        pasta = dm.pasta_backups()
        if os.path.isdir(pasta):
            os.startfile(pasta)
        else:
            aviso(self, "Ainda não existe nenhuma cópia do registro. Elas são criadas quando "
                        "você remove restos do registro, na pasta:\n%s" % pasta)

    # --- fila de desinstalacao ----------------------------------------------

    def _itens_marcados(self):
        todos = self.todos["programa"] + self.todos["app"]
        return [p for p in todos if self._chave(p) in self.marcados]

    def _desinstalar(self):
        if self.trabalhando:
            return
        itens = self._itens_marcados()
        if not itens:
            p = self._selecionado()
            if not p:
                return
            itens = [p]
        bloqueados = [p for p in itens if p["tipo"] == "programa" and dm.bloqueio(p)]
        itens = [p for p in itens if p not in bloqueados]
        if bloqueados:
            aviso(self, "Não podem ser desinstalados aqui e foram deixados de fora:\n" +
                  "\n".join("%s: %s" % (p["nome"], dm.bloqueio(p)) for p in bloqueados),
                  wx.ICON_WARNING)
        if not itens:
            return
        silencioso = self.silencioso.GetValue()
        sem_desinst = [p for p in itens if p["tipo"] == "programa" and not dm.comando_desinstalar(p)[0]]

        # um item so, sem desinstalador: oferece a remocao forcada
        if len(itens) == 1 and sem_desinst:
            p = itens[0]
            motivo = dm.comando_desinstalar(p)[1]
            if perguntar(self, "Não dá para desinstalar %s do jeito normal: %s.\n\nQuer procurar e "
                               "remover os restos dele mesmo assim (remoção forçada)? Você vai "
                               "poder ver e escolher cada item antes." % (p["nome"], motivo),
                         "&Sim, procurar restos"):
                self.fila, self.feitos = [], []
                self._procurar_restos([(p, True)], forcado=True)
            return
        itens = [p for p in itens if p not in sem_desinst]

        if len(itens) == 1:
            texto = "Desinstalar %s?" % itens[0]["nome"]
        else:
            texto = "Desinstalar estes %d itens, um de cada vez?\n\n%s" % (
                len(itens), "\n".join("- " + p["nome"] for p in itens))
        avisos = []
        for p in itens:
            c = dm.cautela(p) if p["tipo"] == "programa" else dm.cautela_app(p)
            if c:
                avisos.append("%s: %s" % (p["nome"], c))
        if avisos:
            texto += "\n\n" + "\n\n".join(avisos)
        if sem_desinst:
            texto += ("\n\nFicam de fora, porque o desinstalador deles não existe mais (use a "
                      "remoção forçada em cada um): %s." % ", ".join(p["nome"] for p in sem_desinst))
        if any(p["tipo"] == "programa" for p in itens):
            if silencioso:
                texto += ("\n\nModo silencioso: os programas que informam um modo silencioso "
                          "oficial são removidos sem perguntas; os outros abrem o desinstalador "
                          "normal.")
            else:
                texto += ("\n\nO desinstalador de cada programa vai abrir. Siga as instruções dele "
                          "e, quando terminar, confirme no LS Cleaner para ir ao próximo.")
        if not perguntar(self, texto, "&Sim, desinstalar"):
            return

        self.fila = list(itens)
        self.feitos = []
        self.total_fila = len(itens)
        self.usar_silencioso = silencioso
        self.estado_ponto = "não criado"
        if self.ponto.GetValue() and m.ADMIN and any(p["tipo"] == "programa" for p in itens):
            self._ocupado(True, "Criando ponto de restauração. Isso pode levar até dois "
                                "minutos, aguarde.")
            nome = itens[0]["nome"] if len(itens) == 1 else "%d programas" % len(itens)

            def trabalho():
                r = dm.criar_ponto_restauracao("LS Cleaner - antes de desinstalar %s" % nome)
                wx.CallAfter(self._ponto_pronto, r)
            threading.Thread(target=trabalho, daemon=True).start()
        else:
            self._proximo()

    def _ponto_pronto(self, r):
        if not self:
            return
        self._ocupado(False)
        if r == "criado":
            leitor.falar("Ponto de restauração criado.")
            self.estado_ponto = "criado"
        elif r == "recente":
            leitor.falar("Já existe um ponto de restauração das últimas 24 horas. Ele será usado.")
            self.estado_ponto = "já existia um das últimas 24 horas"
        else:
            if not perguntar(self, "Não foi possível criar o ponto de restauração (a Proteção do "
                                   "Sistema pode estar desligada).\n\nDesinstalar mesmo assim?",
                             "&Sim, desinstalar"):
                self.fila = []
                return
            self.estado_ponto = "não foi possível criar"
        self._proximo()

    def _proximo(self):
        if not self.fila:
            self._fim_fila()
            return
        p = self.fila.pop(0)
        num = self.total_fila - len(self.fila)
        posicao = "%d de %d" % (num, self.total_fila) if self.total_fila > 1 else ""
        if p["tipo"] == "app":
            self._remover_app(p, posicao)
            return
        silencioso = self.usar_silencioso and dm.tem_modo_silencioso(p)
        exe, args = dm.comando_desinstalar(p, silencioso=silencioso)
        texto = "Desinstalando %s%s%s." % (posicao + ": " if posicao else "", p["nome"],
                                           ", em modo silencioso" if silencioso else "")
        self.status.SetLabel(texto)
        leitor.falar(texto)
        try:
            h = dm.iniciar_processo(exe, args, self.GetHandle())
        except OSError as e:
            aviso(self, "Não foi possível abrir o desinstalador de %s: %s" % (p["nome"], e),
                  wx.ICON_ERROR)
            self.feitos.append((p, False))
            wx.CallAfter(self._proximo)
            return
        dlg = DialogoAguardando(self, p, h, posicao, silencioso, mais=bool(self.fila))
        r = dlg.ShowModal()
        dlg.Destroy()
        dm.fechar_processo(h)
        self.feitos.append((p, not dm.ainda_instalado(p)))
        if r == wx.ID_CANCEL:
            pulados = [x["nome"] for x in self.fila]
            self.fila = []
            if pulados:
                leitor.falar("Fila interrompida.")
                m.gravar_registro(["Fila de desinstalação interrompida. Ficaram de fora: " +
                                   ", ".join(pulados)])
        wx.CallAfter(self._proximo)

    def _remover_app(self, a, posicao):
        self._ocupado(True, "Removendo %s%s, aguarde." % (posicao + ": " if posicao else "", a["nome"]))

        def trabalho():
            ok, msg = dm.remover_app(a)
            wx.CallAfter(self._app_removido, a, ok, msg)
        threading.Thread(target=trabalho, daemon=True).start()

    def _app_removido(self, a, ok, msg):
        if not self:
            return
        self._ocupado(False)
        if not ok:
            aviso(self, "Não foi possível remover %s. %s" % (a["nome"], msg), wx.ICON_ERROR)
        else:
            leitor.falar("%s removido." % a["nome"])
        self.feitos.append((a, ok))
        self._proximo()

    def _fim_fila(self):
        if not self.feitos:
            return
        removidos = [(p, ok) for p, ok in self.feitos if ok]
        nao = [p["nome"] for p, ok in self.feitos if not ok]
        linhas = ["", "=== Desinstalação em %s ===" % datetime.datetime.now().strftime("%d/%m/%Y %H:%M")]
        if any(p["tipo"] == "programa" for p, _ in self.feitos):
            linhas.append("Ponto de restauração: %s" % self.estado_ponto)
        for p, ok in self.feitos:
            linhas.append("%s: %s" % (p["nome"], "desinstalado" if ok else
                                      "continua instalado (desinstalação não concluída)"))
        m.gravar_registro(linhas)
        self.feitos = []
        if nao:
            aviso(self, "Estes continuam instalados (a desinstalação não foi concluída ou foi "
                        "cancelada). Por segurança, os restos deles não são procurados:\n%s"
                  % "\n".join(nao), wx.ICON_WARNING)
        if removidos:
            self._procurar_restos(removidos, forcado=False)
        else:
            self._carregar()

    # --- restos ------------------------------------------------------------

    def _procurar_restos(self, lista, forcado):
        """lista: [(item, removido)]"""
        nomes = ", ".join(p["nome"] for p, _ in lista)
        self._ocupado(True, "Procurando restos de %s, aguarde." % nomes)

        def trabalho():
            todos = dm.listar_programas()
            chaves = {self._chave(p) for p, _ in lista if p["tipo"] == "programa"}
            outros = [o for o in todos if self._chave(o) not in chaves]
            itens, vistos = [], set()
            for p, _ in lista:
                if p["tipo"] == "app":
                    achados = dm.restos_app(p)
                else:
                    ctx = dm.Contexto(p, outros)
                    achados = dm.restos_arquivos(ctx) + dm.restos_registro(ctx, desinstalador_sumiu=forcado)
                for i in achados:
                    if i["texto"].lower() in vistos:
                        continue
                    vistos.add(i["texto"].lower())
                    i["programa"] = p["nome"]
                    itens.append(i)
            wx.CallAfter(self._restos_prontos, lista, itens, forcado)
        threading.Thread(target=trabalho, daemon=True).start()

    def _restos_prontos(self, lista, itens, forcado):
        if not self:
            return
        self._ocupado(False)
        nomes = [p["nome"] for p, _ in lista]
        titulo = nomes[0] if len(nomes) == 1 else "%d programas" % len(nomes)
        m.gravar_registro(["Restos encontrados (%s): %d" % (", ".join(nomes), len(itens))])
        if not itens:
            aviso(self, ("%s: nenhum resto encontrado." if forcado else
                         "Desinstalação concluída: %s. Não ficou nenhum resto.") % ", ".join(nomes))
            self._carregar()
            return
        inicio = ("Remoção forçada: nada vem marcado, confira cada item." if forcado else
                  "Desinstalação concluída.")
        dlg = DialogoRestos(self, {"nome": titulo}, itens, inicio, marcar=not forcado,
                            varios=len(nomes) > 1)
        dlg.ShowModal()
        dlg.Destroy()
        self._carregar()

    def _fechar(self, evt):
        if self.trabalhando and evt.CanVeto():
            aviso(self, "Aguarde a operação em andamento terminar.")
            evt.Veto()
            return
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Destroy()


# ======================================================================
# Aguardando o desinstalador do programa
# ======================================================================

class DialogoAguardando(wx.Dialog):
    def __init__(self, pai, prog, processo, posicao="", silencioso=False, mais=False):
        titulo = "Desinstalando %s" % prog["nome"]
        if posicao:
            titulo += " (%s)" % posicao
        super().__init__(pai, title=titulo, size=(580, 360))
        self.prog = prog
        self.processo = processo
        self.silencioso = silencioso
        self.estado_proc = None
        self.estado_inst = None
        p = wx.Panel(self)
        if silencioso:
            txt = ("%s está sendo removido em modo silencioso, sem perguntas. Aguarde: quando "
                   "terminar, o LS Cleaner avisa e segue sozinho." % prog["nome"])
        else:
            txt = ("O desinstalador de %s foi aberto. Use Alt+Tab para ir até ele e siga as "
                   "instruções.\n\nQuando ele terminar, volte para esta janela e escolha "
                   "\"Terminou\". A situação abaixo é atualizada sozinha e o LS Cleaner avisa "
                   "quando algo muda." % prog["nome"])
        info = wx.StaticText(p, label=txt)
        info.Wrap(540)
        lbl = wx.StaticText(p, label="&Situação:")
        self.estado = wx.TextCtrl(p, style=wx.TE_MULTILINE | wx.TE_READONLY, size=(-1, 60))
        self.bt_ok = wx.Button(p, wx.ID_OK, "&Terminou, ir para o próximo" if mais
                               else "&Terminou, procurar restos")
        bt_parar = wx.Button(p, wx.ID_CANCEL, "&Parar a fila" if mais else "&Cancelar")
        s = wx.BoxSizer(wx.VERTICAL)
        s.Add(info, 0, wx.ALL, 8)
        s.Add(lbl, 0, wx.LEFT, 8)
        s.Add(self.estado, 0, wx.EXPAND | wx.ALL, 8)
        l = wx.BoxSizer(wx.HORIZONTAL)
        l.Add(self.bt_ok, 0, wx.RIGHT, 6)
        l.Add(bt_parar, 0)
        s.Add(l, 0, wx.ALL, 8)
        p.SetSizer(s)
        self.timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, self._verificar, self.timer)
        self.Bind(wx.EVT_WINDOW_DESTROY, lambda e: (self.timer.Stop(), e.Skip()))
        self.checando = False
        self._verificar()
        self.timer.Start(2000)

    def _verificar(self, evt=None):
        if self.checando:
            return
        self.checando = True

        def trabalho():
            fim = dm.processo_terminou(self.processo)
            inst = dm.ainda_instalado(self.prog)
            wx.CallAfter(self._atualizar, fim, inst)
        threading.Thread(target=trabalho, daemon=True).start()

    def _atualizar(self, fim, inst):
        if not self:
            return
        self.checando = False
        txt_proc = ("O desinstalador fechou." if fim else
                    "O desinstalador ainda está aberto.")
        txt_inst = ("%s saiu da lista de programas instalados." % self.prog["nome"] if not inst
                    else "%s ainda aparece na lista de programas instalados." % self.prog["nome"])
        self.estado.SetValue(txt_proc + "\n" + txt_inst)
        if self.silencioso and fim:
            # modo silencioso: quando o processo termina, segue sozinho
            self.timer.Stop()
            leitor.falar(("%s removido." % self.prog["nome"]) if not inst else
                         ("O desinstalador de %s terminou, mas ele ainda aparece como instalado."
                          % self.prog["nome"]))
            wx.CallLater(1500, lambda: self and self.IsModal() and self.EndModal(wx.ID_OK))
            return
        if self.estado_proc is not None and fim != self.estado_proc and fim:
            leitor.falar(txt_proc)
        if self.estado_inst is not None and inst != self.estado_inst and not inst:
            leitor.falar(txt_inst + " Escolha Terminou.")
            self.bt_ok.SetDefault()
        self.estado_proc, self.estado_inst = fim, inst


# ======================================================================
# Restos encontrados
# ======================================================================

class DialogoRestos(wx.Dialog):
    def __init__(self, pai, prog, itens, inicio, marcar=True, varios=False):
        super().__init__(pai, title="Restos de %s" % prog["nome"], size=(780, 600),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.prog = prog
        self.varios = varios
        ordem = {dm.CERTEZA: 0, dm.PROVAVEL: 1, dm.PARECIDO: 2}
        self.itens = sorted(itens, key=lambda i: (i.get("programa", "").lower() if varios else "",
                                                  ordem.get(i["nivel"], 3), i["tipo"] == "registro",
                                                  i["texto"].lower()))
        p = wx.Panel(self)
        n_reg = sum(1 for i in self.itens if i["tipo"] == "registro")
        info = wx.StaticText(p, label=(
            "%s Foram encontrados %d resto(s). Marcado = será removido.\n"
            "Já vêm marcados só os restos com certeza que não guardam dados seus. Pastas de "
            "dados do usuário e chaves do registro vêm desmarcadas: confira e marque se quiser.\n"
            "Arquivos e pastas vão para a Lixeira. Do registro, uma cópia é salva antes de apagar, "
            "para você poder desfazer." % (inicio, len(self.itens))))
        info.Wrap(740)
        lbl = wx.StaticText(p, label="&Restos encontrados (Espaço marca ou desmarca):")
        self.lista = wx.CheckListBox(p, choices=[self._rotulo(i) for i in self.itens])
        for n, i in enumerate(self.itens):
            self.lista.Check(n, marcar and dm.marcado_por_padrao(i))
        lbl_det = wx.StaticText(p, label="&Detalhes:")
        self.det = wx.TextCtrl(p, style=wx.TE_MULTILINE | wx.TE_READONLY, size=(-1, 90))
        bt_certeza = wx.Button(p, label="Marcar todos com c&erteza")
        bt_nada = wx.Button(p, label="Desmarcar &tudo")
        bt_abrir = wx.Button(p, label="Abrir no E&xplorador")
        self.bt_remover = wx.Button(p, label="Re&mover marcados")
        bt_fechar = wx.Button(p, wx.ID_CANCEL, "&Fechar sem remover")
        s = wx.BoxSizer(wx.VERTICAL)
        s.Add(info, 0, wx.ALL, 8)
        s.Add(lbl, 0, wx.LEFT, 8)
        s.Add(self.lista, 1, wx.EXPAND | wx.ALL, 8)
        s.Add(lbl_det, 0, wx.LEFT, 8)
        s.Add(self.det, 0, wx.EXPAND | wx.ALL, 8)
        l = wx.BoxSizer(wx.HORIZONTAL)
        for b in (bt_certeza, bt_nada, bt_abrir, self.bt_remover, bt_fechar):
            l.Add(b, 0, wx.RIGHT, 6)
        s.Add(l, 0, wx.ALL, 8)
        p.SetSizer(s)
        self.lista.Bind(wx.EVT_LISTBOX, lambda e: self._detalhes())
        bt_certeza.Bind(wx.EVT_BUTTON, self._marcar_certeza)
        bt_nada.Bind(wx.EVT_BUTTON, self._desmarcar)
        bt_abrir.Bind(wx.EVT_BUTTON, self._abrir)
        self.bt_remover.Bind(wx.EVT_BUTTON, self._remover)
        if self.itens:
            self.lista.SetSelection(0)
        self._detalhes()
        self.lista.SetFocus()
        leitor.falar("%s Foram encontrados %d restos, %d no registro." % (inicio, len(self.itens), n_reg))

    def _rotulo(self, i):
        nivel = i["nivel"]
        if i.get("dados_usuario"):
            nivel += ", dados do usuário"
        tipo = {"pasta": "Pasta", "atalho": "Atalho quebrado", "registro": "Registro"}[i["tipo"]]
        txt = "%s - %s - %s" % (nivel, tipo, i["texto"])
        if self.varios and i.get("programa"):
            txt = "%s - %s" % (i["programa"], txt)
        if i["tipo"] == "pasta":
            txt += " - %s" % m.fmt_tamanho(i["tamanho"])
        return txt

    def _detalhes(self):
        n = self.lista.GetSelection()
        if n == wx.NOT_FOUND or not self.itens:
            self.det.SetValue("")
            return
        i = self.itens[n]
        linhas = (["Programa: %s" % i["programa"]] if i.get("programa") else []) + [
                  "Local: %s" % i["texto"], "Nível de certeza: %s" % i["nivel"],
                  "Por que foi encontrado: %s" % i["motivo"]]
        if i.get("dados_usuario"):
            linhas.append("Esta pasta pode guardar configurações, perfis ou arquivos que você usou "
                          "no programa. Se for reinstalar o programa depois, talvez queira mantê-la.")
        if i["tipo"] == "registro":
            linhas.append("Antes de apagar, uma cópia .reg é salva. Para desfazer, abra a cópia.")
        else:
            linhas.append("Vai para a Lixeira, de onde pode ser recuperado.")
        self.det.SetValue("\n".join(linhas))

    def _marcar_certeza(self, evt):
        for n, i in enumerate(self.itens):
            if i["nivel"] == dm.CERTEZA:
                self.lista.Check(n, True)
        leitor.falar("Marcados todos os restos com certeza.")
        self.lista.SetFocus()

    def _desmarcar(self, evt):
        for n in range(len(self.itens)):
            self.lista.Check(n, False)
        leitor.falar("Tudo desmarcado.")
        self.lista.SetFocus()

    def _abrir(self, evt):
        n = self.lista.GetSelection()
        if n == wx.NOT_FOUND:
            return
        i = self.itens[n]
        if i["tipo"] == "registro":
            aviso(self, "Este item fica no registro do Windows, não numa pasta:\n%s" % i["texto"])
        else:
            m.abrir_no_explorador(i["caminho"])

    def _remover(self, evt):
        marcados = [i for n, i in enumerate(self.itens) if self.lista.IsChecked(n)]
        if not marcados:
            aviso(self, "Nenhum resto marcado.")
            return
        arq = [i for i in marcados if i["tipo"] != "registro"]
        reg = [i for i in marcados if i["tipo"] == "registro"]
        tam = sum(i["tamanho"] for i in arq)
        texto = "Remover %d resto(s)?\n\n" % len(marcados)
        if arq:
            texto += "%d arquivo(s) ou pasta(s) vão para a Lixeira (%s).\n" % (len(arq), m.fmt_tamanho(tam))
        if reg:
            texto += ("%d chave(s) do registro serão apagadas, com cópia salva antes em:\n%s\n"
                      % (len(reg), dm.pasta_backups()))
        if any(i.get("dados_usuario") for i in arq):
            texto += "\nATENÇÃO: há pastas de dados do usuário marcadas (configurações e perfis).\n"
        if not perguntar(self, texto, "&Sim, remover"):
            return
        with wx.BusyCursor():
            linhas, pasta = dm.remover_restos(marcados, self.prog["nome"], self.GetHandle())
        m.gravar_registro(["Restos de %s:" % self.prog["nome"]] + linhas)
        falhas = sum(1 for l in linhas if l.startswith(("Não", "Registro NÃO", "Registro não")))
        resumo = "Restos removidos: %d de %d." % (len(marcados) - falhas, len(marcados))
        if pasta:
            resumo += " Cópia do registro salva em: %s" % pasta
        if falhas:
            resumo += " %d não puderam ser removidos; veja o registro de limpezas." % falhas
        aviso(self, resumo)
        self.EndModal(wx.ID_OK)
