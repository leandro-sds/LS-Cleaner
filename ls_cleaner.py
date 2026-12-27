# -*- coding: utf-8 -*-
"""
LS Cleaner - limpeza segura e acessível para Windows.

Uso:
  LSCleaner.exe          abre a janela
  LSCleaner.exe /auto    limpa os itens marcados sem abrir janela
                          (usado pela limpeza agendada)
"""

import os
import sys
import time
import datetime
import threading
import ctypes

import motor as m


def main_auto():
    m.executar_auto()


if any(a.lower() in ("/auto", "--auto", "-auto") for a in sys.argv[1:]):
    if m.IS_WIN:
        main_auto()
    sys.exit(0)

import wx                     # noqa: E402  (so carrega a interface quando precisa)
import ferramentas as fer     # noqa: E402
import leitor                 # noqa: E402
import desinstalador          # noqa: E402

INTERVALO_AVISO = 30          # segundos entre os avisos falados


class Janela(wx.Frame):
    def __init__(self):
        titulo = "%s %s" % (m.APP_NOME, m.APP_VERSAO)
        if m.ADMIN:
            titulo += " - modo administrador"
        super().__init__(None, title=titulo, size=(800, 700))
        self.categorias = m.montar_categorias()
        self.resultados = None
        self.trabalhando = False
        self.cancelar = threading.Event()

        painel = wx.Panel(self)

        lbl_itens = wx.StaticText(painel, label="&Itens para limpar (Espaço marca ou desmarca):")
        self.lista = wx.CheckListBox(painel, choices=[self._rotulo(c) for c in self.categorias])

        lbl_desc = wx.StaticText(painel, label="&Descrição do item selecionado:")
        self.desc = wx.TextCtrl(painel, style=wx.TE_MULTILINE | wx.TE_READONLY, size=(-1, 80))

        # No wx, a ordem do Tab segue a ordem em que os controles sao criados.
        # Por isso eles sao criados exatamente na ordem em que aparecem.
        self.bt_padrao = wx.Button(painel, label="Marcar &padrão")
        self.bt_todos = wx.Button(painel, label="Marcar &todos")
        self.bt_nenhum = wx.Button(painel, label="&Nenhum")

        self.bt_analisar = wx.Button(painel, label="&Analisar")
        self.bt_limpar = wx.Button(painel, label="&Limpar")
        self.bt_cancelar = wx.Button(painel, label="&Cancelar")

        lbl_res = wx.StaticText(painel, label="Res&ultado:")
        self.res = wx.ListBox(painel, size=(-1, 150))

        self.status = wx.StaticText(painel, label="Pronto. Marque os itens e escolha Analisar.")
        self.gauge = wx.Gauge(painel, range=100)

        lbl_log = wx.StaticText(painel, label="Re&gistro:")
        self.log = wx.TextCtrl(painel, style=wx.TE_MULTILINE | wx.TE_READONLY, size=(-1, 100))

        self.bt_relatorio = wx.Button(painel, label="&Salvar relatório")
        self.bt_admin = wx.Button(painel, label="Reiniciar como ad&ministrador")
        self.bt_ferramentas = wx.Button(painel, label="&Ferramentas...")
        self.bt_ajuda = wx.Button(painel, label="A&juda...")
        self.bt_sair = wx.Button(painel, label="Sai&r")

        if m.ADMIN:
            self.bt_admin.Hide()
        self.bt_limpar.Disable()
        self.bt_cancelar.Disable()

        s = wx.BoxSizer(wx.VERTICAL)
        s.Add(lbl_itens, 0, wx.LEFT | wx.TOP, 8)
        s.Add(self.lista, 1, wx.EXPAND | wx.ALL, 8)
        s.Add(lbl_desc, 0, wx.LEFT, 8)
        s.Add(self.desc, 0, wx.EXPAND | wx.ALL, 8)
        linha1 = wx.BoxSizer(wx.HORIZONTAL)
        for b in (self.bt_padrao, self.bt_todos, self.bt_nenhum):
            linha1.Add(b, 0, wx.RIGHT, 6)
        s.Add(linha1, 0, wx.LEFT | wx.BOTTOM, 8)
        linha2 = wx.BoxSizer(wx.HORIZONTAL)
        for b in (self.bt_analisar, self.bt_limpar, self.bt_cancelar):
            linha2.Add(b, 0, wx.RIGHT, 6)
        s.Add(linha2, 0, wx.LEFT | wx.BOTTOM, 8)
        s.Add(lbl_res, 0, wx.LEFT, 8)
        s.Add(self.res, 1, wx.EXPAND | wx.ALL, 8)
        s.Add(self.status, 0, wx.LEFT | wx.RIGHT, 8)
        s.Add(self.gauge, 0, wx.EXPAND | wx.ALL, 8)
        s.Add(lbl_log, 0, wx.LEFT, 8)
        s.Add(self.log, 1, wx.EXPAND | wx.ALL, 8)
        linha3 = wx.BoxSizer(wx.HORIZONTAL)
        for b in (self.bt_relatorio, self.bt_admin, self.bt_ferramentas, self.bt_ajuda,
                  self.bt_sair):
            linha3.Add(b, 0, wx.RIGHT, 6)
        s.Add(linha3, 0, wx.LEFT | wx.BOTTOM, 8)
        painel.SetSizer(s)

        self.lista.Bind(wx.EVT_LISTBOX, self._ao_selecionar)
        self.lista.Bind(wx.EVT_CHECKLISTBOX, self._ao_marcar)
        self.bt_padrao.Bind(wx.EVT_BUTTON, lambda e: self._marcar("padrao"))
        self.bt_todos.Bind(wx.EVT_BUTTON, lambda e: self._marcar("todos"))
        self.bt_nenhum.Bind(wx.EVT_BUTTON, lambda e: self._marcar("nenhum"))
        self.bt_ferramentas.Bind(wx.EVT_BUTTON, self._menu_ferramentas)
        self.bt_analisar.Bind(wx.EVT_BUTTON, self._analisar)
        self.bt_limpar.Bind(wx.EVT_BUTTON, self._limpar)
        self.bt_cancelar.Bind(wx.EVT_BUTTON, self._cancelar)
        self.bt_admin.Bind(wx.EVT_BUTTON, self._reiniciar_admin)
        self.bt_relatorio.Bind(wx.EVT_BUTTON, self._salvar_relatorio)
        self.bt_ajuda.Bind(wx.EVT_BUTTON, self._menu_ajuda)
        self.bt_sair.Bind(wx.EVT_BUTTON, lambda e: self.Close())
        self.Bind(wx.EVT_CLOSE, self._ao_fechar)

        ids = wx.NewIdRef(), wx.NewIdRef(), wx.NewIdRef()
        self.Bind(wx.EVT_MENU, self._analisar, id=ids[0])
        self.Bind(wx.EVT_MENU, lambda e: self.Close(), id=ids[1])
        self.Bind(wx.EVT_MENU, lambda e: self._abrir_leiame(), id=ids[2])
        self.SetAcceleratorTable(wx.AcceleratorTable([
            (wx.ACCEL_NORMAL, wx.WXK_F5, ids[0]),
            (wx.ACCEL_NORMAL, wx.WXK_ESCAPE, ids[1]),
            (wx.ACCEL_NORMAL, wx.WXK_F1, ids[2]),
        ]))

        self._aplicar_config()
        if self.categorias:
            self.lista.SetSelection(0)
            self._mostrar_desc(0)
        self.bt_analisar.SetDefault()
        self.Centre()
        self.lista.SetFocus()
        self.item_acao = ""
        self.item_nome = None
        self.item_inicio = 0
        self.item_ultimo_aviso = 0
        self.item_andamento = None
        self.timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, self._ao_timer, self.timer)
        m.ANDAMENTO = lambda t: wx.CallAfter(self._set_andamento, t)
        self._log("%s %s iniciado%s." % (m.APP_NOME, m.APP_VERSAO,
                                         " no modo administrador" if m.ADMIN else ""))

    # --- auxiliares -----------------------------------------------------

    def _rotulo(self, c):
        txt = "%s: %s" % (c.grupo, c.nome)
        if c.admin and not m.ADMIN:
            txt += " (precisa de administrador)"
        return txt

    def _aplicar_config(self):
        marcados = m.ler_config().get("marcados")
        for i, c in enumerate(self.categorias):
            if isinstance(marcados, list):
                self.lista.Check(i, c.chave in marcados)
            else:
                self.lista.Check(i, c.padrao)

    def _salvar_config(self):
        marcados = [c.chave for i, c in enumerate(self.categorias) if self.lista.IsChecked(i)]
        m.gravar_config({"marcados": marcados})

    def _log(self, texto):
        hora = datetime.datetime.now().strftime("%H:%M:%S")
        self.log.AppendText("[%s] %s\n" % (hora, texto))

    def _set_status(self, texto):
        self.status.SetLabel(texto)

    def _mostrar_desc(self, i):
        if 0 <= i < len(self.categorias):
            self.desc.SetValue(self.categorias[i].descricao)

    def _ao_selecionar(self, evt):
        self._mostrar_desc(evt.GetSelection())

    def _invalidar(self):
        if self.resultados is not None:
            self.resultados = None
            self.bt_limpar.Disable()
            self._set_status("A seleção mudou. Analise de novo antes de limpar.")

    def _ao_marcar(self, evt):
        self._invalidar()
        self._salvar_config()

    def _marcar(self, modo):
        for i, c in enumerate(self.categorias):
            if modo == "padrao":
                self.lista.Check(i, c.padrao)
            elif modo == "todos":
                self.lista.Check(i, True)
            else:
                self.lista.Check(i, False)
        self._invalidar()
        self._salvar_config()
        self.lista.SetFocus()

    def _modo_trabalho(self, ligado):
        self.trabalhando = ligado
        for b in (self.bt_analisar, self.bt_padrao, self.bt_todos, self.bt_nenhum,
                  self.bt_ferramentas, self.bt_admin, self.lista):
            b.Enable(not ligado)
        self.bt_cancelar.Enable(ligado)
        if ligado:
            self.bt_limpar.Disable()
            self.cancelar.clear()
            self.bt_cancelar.SetFocus()

    # --- acompanhamento falado ------------------------------------------

    @staticmethod
    def _tempo_falado(seg):
        seg = int(seg)
        mi, se = divmod(seg, 60)
        if mi == 0:
            return "%d segundos" % se
        txt = "%d minuto%s" % (mi, "" if mi == 1 else "s")
        if se:
            txt += " e %d segundos" % se
        return txt

    def _inicio_item(self, acao, nome, demorado):
        """Chamado quando comeca cada item da analise ou da limpeza."""
        self.item_acao = acao
        self.item_nome = nome
        self.item_inicio = time.time()
        self.item_ultimo_aviso = self.item_inicio
        self.item_andamento = None
        if demorado:
            leitor.falar("Começando: %s. Isso pode levar vários minutos. Vou avisando a cada %d "
                         "segundos." % (nome, INTERVALO_AVISO))
        if not self.timer.IsRunning():
            self.timer.Start(1000)

    def _set_andamento(self, texto):
        self.item_andamento = texto

    def _ao_timer(self, evt):
        if not self.trabalhando or not self.item_nome:
            return
        agora = time.time()
        decorrido = agora - self.item_inicio
        if decorrido < 3:
            return
        status = "%s: %s, em andamento há %s" % (self.item_acao, self.item_nome,
                                                 self._tempo_falado(decorrido))
        if self.item_andamento:
            status += ", %s" % self.item_andamento
        self._set_status(status)
        if agora - self.item_ultimo_aviso >= INTERVALO_AVISO:
            self.item_ultimo_aviso = agora
            fala = "Ainda trabalhando em %s, %s" % (self.item_nome, self._tempo_falado(decorrido))
            if self.item_andamento:
                fala += ", %s" % self.item_andamento
            leitor.falar(fala)

    def _parar_acompanhamento(self):
        self.timer.Stop()
        self.item_nome = None
        self.item_andamento = None

    def _progresso(self, valor, maximo, texto=None):
        self.gauge.SetRange(max(1, maximo))
        self.gauge.SetValue(min(valor, max(1, maximo)))
        if texto:
            self._set_status(texto)

    # --- ferramentas ----------------------------------------------------

    def _menu_ferramentas(self, evt):
        menu = wx.Menu()
        opcoes = [
            ("Desinstalar &programas...", self._abrir_desinstalador),
            ("Programas que &iniciam com o Windows...", self._abrir_inicializacao),
            ("&Analisador de disco (o que ocupa espaço)...", self._abrir_analisador),
            ("Arquivos &duplicados...", self._abrir_duplicados),
            ("Arquivo de &hibernação...", self._abrir_hibernacao),
            ("Armazenamento reser&vado do Windows...", self._abrir_reservado),
            ("&Criptografia do disco (BitLocker)...", self._abrir_bitlocker),
            ("Histórico do E&xecutar (Windows+R)...", self._abrir_historico_executar),
            ("&Sites para manter conectado (cookies)...", self._abrir_sites),
            ("Limpeza automática a&gendada...", self._abrir_agendar),
            ("Abrir o &registro de limpezas", self._abrir_registro),
        ]
        for texto, func in opcoes:
            item = menu.Append(wx.ID_ANY, texto)
            self.Bind(wx.EVT_MENU, lambda e, f=func: f(), item)
        self.PopupMenu(menu, self.bt_ferramentas.GetPosition())
        menu.Destroy()

    def _modal(self, classe):
        dlg = classe(self)
        r = dlg.ShowModal()
        return dlg, r

    def _abrir_inicializacao(self):
        dlg, _ = self._modal(fer.DialogoInicializacao)
        dlg.Destroy()
        self.bt_ferramentas.SetFocus()

    def _abrir_analisador(self):
        dlg = fer.DialogoAnalisador(self)
        dlg.ShowModal()
        dlg.Destroy()
        self.bt_ferramentas.SetFocus()

    def _abrir_duplicados(self):
        dlg = fer.DialogoDuplicados(self)
        dlg.ShowModal()
        dlg.Destroy()
        self.bt_ferramentas.SetFocus()

    def _abrir_desinstalador(self):
        dlg = desinstalador.DialogoDesinstalador(self)
        dlg.ShowModal()
        dlg.Destroy()
        self.bt_ferramentas.SetFocus()

    def _abrir_hibernacao(self):
        dlg, _ = self._modal(fer.DialogoHibernacao)
        dlg.Destroy()
        self.bt_ferramentas.SetFocus()

    def _abrir_reservado(self):
        dlg, _ = self._modal(fer.DialogoArmazenamentoReservado)
        dlg.Destroy()
        self.bt_ferramentas.SetFocus()

    def _abrir_bitlocker(self):
        dlg, _ = self._modal(fer.DialogoBitLocker)
        dlg.Destroy()
        self.bt_ferramentas.SetFocus()

    def _abrir_historico_executar(self):
        dlg, _ = self._modal(fer.DialogoHistoricoExecutar)
        dlg.Destroy()
        self.bt_ferramentas.SetFocus()

    def _menu_ajuda(self, evt):
        menu = wx.Menu()
        opcoes = [
            ("&Leia-me\tF1", self._abrir_leiame),
            ("&Colabore com o desenvolvedor (abre o site)", self._abrir_colabore),
            ("&Sobre o LS Cleaner...", self._abrir_sobre),
        ]
        for texto, func in opcoes:
            item = menu.Append(wx.ID_ANY, texto)
            self.Bind(wx.EVT_MENU, lambda e, f=func: f(), item)
        self.PopupMenu(menu, self.bt_ajuda.GetPosition())
        menu.Destroy()

    def _abrir_sobre(self):
        dlg, _ = self._modal(fer.DialogoSobre)
        dlg.Destroy()
        self.bt_ajuda.SetFocus()

    def _abrir_colabore(self):
        leitor.falar("Abrindo a página de colaboração no navegador.")
        if not wx.LaunchDefaultBrowser(m.URL_COLABORE):
            wx.MessageBox("Não foi possível abrir o navegador. O endereço é:\n" + m.URL_COLABORE,
                          "Colabore", wx.OK | wx.ICON_INFORMATION, self)

    def _abrir_sites(self):
        dlg, r = self._modal(fer.DialogoSites)
        if r == wx.ID_OK:
            m.MANTER_SITES[:] = dlg.sites
            m.gravar_config({"manter_sites": dlg.sites})
            self._invalidar()
            self._log("Sites para manter conectado: %s" % (", ".join(dlg.sites) or "nenhum"))
        dlg.Destroy()
        self.bt_ferramentas.SetFocus()

    def _abrir_agendar(self):
        dlg, _ = self._modal(fer.DialogoAgendar)
        dlg.Destroy()
        self.bt_ferramentas.SetFocus()

    def _abrir_registro(self):
        arq = m.arquivo_registro()
        if os.path.isfile(arq):
            os.startfile(arq)
        else:
            wx.MessageBox("Ainda não existe registro. Ele é criado na primeira limpeza, em:\n%s"
                          % arq, m.APP_NOME, wx.OK | wx.ICON_INFORMATION, self)

    def _abrir_leiame(self):
        base = os.path.dirname(sys.executable if m.COMPILADO
                               else os.path.abspath(__file__))
        arq = os.path.join(base, "LEIA-ME.txt")
        if os.path.isfile(arq):
            os.startfile(arq)
        else:
            wx.MessageBox("Arquivo LEIA-ME.txt não encontrado.", m.APP_NOME, wx.OK, self)

    # --- analise --------------------------------------------------------

    def _analisar(self, evt=None):
        if self.trabalhando:
            return
        cats = [c for i, c in enumerate(self.categorias) if self.lista.IsChecked(i)]
        if not cats:
            wx.MessageBox("Marque pelo menos um item para analisar.", m.APP_NOME,
                          wx.OK | wx.ICON_INFORMATION, self)
            return
        self.res.Clear()
        self.resultados = None
        self._modo_trabalho(True)
        self._log("Análise iniciada.")
        threading.Thread(target=self._thread_analise, args=(cats,), daemon=True).start()

    def _thread_analise(self, cats):
        em_exec = m.processos_em_execucao()
        resultados = []
        for i, c in enumerate(cats):
            if self.cancelar.is_set():
                break
            wx.CallAfter(self._progresso, i, len(cats), "Analisando: %s" % c.nome)
            wx.CallAfter(self._inicio_item, "Analisando", c.nome, False)
            try:
                r = c.analisar(em_exec, self.cancelar.is_set)
            except Exception as e:
                r = m.Resultado(c)
                r.pulado = True
                r.avisos.append("erro: %s" % e)
            resultados.append(r)
            wx.CallAfter(self._mostrar_resultado, r)
        wx.CallAfter(self._fim_analise, resultados, self.cancelar.is_set())

    def _mostrar_resultado(self, r):
        self.res.Append(r.texto())
        self._log(r.texto())

    def _fim_analise(self, resultados, cancelado):
        self._parar_acompanhamento()
        self._modo_trabalho(False)
        self.gauge.SetValue(0)
        if cancelado:
            self._set_status("Análise cancelada.")
            self._log("Análise cancelada.")
            self.lista.SetFocus()
            return
        validos = [r for r in resultados if not r.pulado and r.itens > 0]
        total = sum(r.total for r in validos)
        self.res.Append("TOTAL estimado: %s podem ser liberados" % m.fmt_tamanho(total))
        self._log("Análise concluída. Total estimado: %s." % m.fmt_tamanho(total))
        self._set_status("Análise concluída: cerca de %s podem ser liberados." % m.fmt_tamanho(total))
        if validos:
            self.resultados = resultados
            self.bt_limpar.Enable()
            msg = ("Análise concluída.\n\nPodem ser liberados cerca de %s.\n\n"
                   "Confira a lista de resultados e escolha Limpar para apagar."
                   % m.fmt_tamanho(total))
        else:
            msg = "Análise concluída. Não foi encontrado nada para limpar nos itens marcados."
        wx.MessageBox(msg, m.APP_NOME, wx.OK | wx.ICON_INFORMATION, self)
        self.res.SetFocus()
        if self.res.GetCount():
            self.res.SetSelection(0)

    # --- limpeza --------------------------------------------------------

    def _limpar(self, evt=None):
        if self.trabalhando or not self.resultados:
            return
        validos = [r for r in self.resultados if not r.pulado and r.itens > 0]
        total = sum(r.total for r in validos)
        msg = ("Será liberado cerca de %s.\n\nItens: %s.\n\n"
               % (m.fmt_tamanho(total), ", ".join(r.cat.nome for r in validos)))
        chaves = {r.cat.chave for r in validos}
        if "cookies" in chaves:
            msg += ("COOKIES: você será desconectado de todos os sites, menos: %s.\n\n"
                    % (", ".join(m.MANTER_SITES) or "nenhum (a lista está vazia)"))
        if "windows_old" in chaves:
            msg += "WINDOWS.OLD: não será mais possível voltar para a versão anterior do Windows.\n\n"
        if any(r.cat.demorado for r in validos):
            msg += "Alguns itens usam ferramentas do Windows e podem demorar vários minutos.\n\n"
        msg += "Esta ação não pode ser desfeita. Deseja continuar?"
        dlg = wx.MessageDialog(self, msg, m.APP_NOME, wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING)
        dlg.SetYesNoLabels("&Sim, limpar", "&Não")
        resp = dlg.ShowModal()
        dlg.Destroy()
        if resp != wx.ID_YES:
            return
        self._modo_trabalho(True)
        self._log("Limpeza iniciada.")
        threading.Thread(target=self._thread_limpeza, args=(validos,), daemon=True).start()

    def _thread_limpeza(self, validos):
        em_exec = m.processos_em_execucao()
        total_passos = max(1, sum(m.quantidade_passos(r) for r in validos))
        feito = [0]

        def progresso(n):
            feito[0] += n
            if feito[0] % 200 == 0 or n > 1:
                wx.CallAfter(self._progresso, feito[0], total_passos)

        soma_apagados = soma_falhas = soma_liberado = 0
        linhas = []
        for r in validos:
            if self.cancelar.is_set():
                break
            c = r.cat
            if any(p in em_exec for p in c.processos):
                linhas.append("%s: pulado, o %s foi aberto depois da análise." % (c.nome, c.programa))
                continue
            texto = "Limpando: %s" % c.nome
            if c.demorado:
                texto += " (pode demorar vários minutos, aguarde)"
            wx.CallAfter(self._progresso, feito[0], total_passos, texto)
            wx.CallAfter(self._inicio_item, "Limpando", c.nome, c.demorado)
            try:
                a, f, lib = m.limpar_resultado(r, em_exec, self.cancelar.is_set, progresso)
            except Exception as e:
                linhas.append("%s: erro durante a limpeza: %s" % (c.nome, e))
                continue
            soma_apagados += a
            soma_falhas += f
            soma_liberado += lib
            linha = m.linha_resultado(c, a, f, lib)
            linhas.append(linha)
        wx.CallAfter(self._fim_limpeza, linhas, soma_liberado, self.cancelar.is_set())

    def _fim_limpeza(self, linhas, liberado, cancelado):
        self._parar_acompanhamento()
        self._modo_trabalho(False)
        self.gauge.SetValue(0)
        self.resultados = None
        self.bt_limpar.Disable()
        self.res.Clear()
        for l in linhas:
            self.res.Append(l)
            self._log(l)
        fim = "Limpeza cancelada" if cancelado else "Limpeza concluída"
        resumo = "%s: %s liberados no total." % (fim, m.fmt_tamanho(liberado))
        self.res.Append(resumo)
        self._log(resumo)
        self._set_status(resumo)
        m.gravar_registro(["", "=== Limpeza em %s%s ===" % (
            datetime.datetime.now().strftime("%d/%m/%Y %H:%M"),
            " (administrador)" if m.ADMIN else "")] + linhas + [resumo])
        wx.MessageBox(resumo, m.APP_NOME, wx.OK | wx.ICON_INFORMATION, self)
        self.res.SetFocus()
        self.res.SetSelection(self.res.GetCount() - 1)

    # --- outros ---------------------------------------------------------

    def _cancelar(self, evt=None):
        if self.trabalhando:
            self.cancelar.set()
            self._set_status("Cancelando, aguarde (ferramentas do Windows em andamento "
                             "terminam primeiro)...")

    def _reiniciar_admin(self, evt=None):
        if m.COMPILADO:
            exe, params = sys.executable, ""
        else:
            exe, params = sys.executable, '"%s"' % os.path.abspath(__file__)
        ret = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1)
        if ret > 32:
            self._salvar_config()
            self.Destroy()
        else:
            wx.MessageBox("Não foi possível reiniciar como administrador "
                          "(talvez a permissão tenha sido negada).",
                          m.APP_NOME, wx.OK | wx.ICON_WARNING, self)

    def _salvar_relatorio(self, evt=None):
        pasta = m.P.get("documentos") or m.P.get("perfil") or ""
        nome = "Relatório LS Cleaner %s.txt" % datetime.datetime.now().strftime("%Y-%m-%d %H-%M")
        dlg = wx.FileDialog(self, "Salvar relatório", defaultDir=pasta, defaultFile=nome,
                            wildcard="Texto (*.txt)|*.txt",
                            style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT)
        if dlg.ShowModal() == wx.ID_OK:
            try:
                with open(dlg.GetPath(), "w", encoding="utf-8-sig") as f:
                    f.write(self.log.GetValue())
                wx.MessageBox("Relatório salvo.", m.APP_NOME, wx.OK | wx.ICON_INFORMATION, self)
            except OSError as e:
                wx.MessageBox("Erro ao salvar: %s" % e, m.APP_NOME, wx.OK | wx.ICON_ERROR, self)
        dlg.Destroy()

    def _ao_fechar(self, evt):
        if self.trabalhando and evt.CanVeto():
            wx.MessageBox("Uma operação está em andamento. Use o botão Cancelar e "
                          "espere terminar antes de sair.", m.APP_NOME,
                          wx.OK | wx.ICON_INFORMATION, self)
            evt.Veto()
            return
        self._salvar_config()
        self.Destroy()


def main():
    if not m.IS_WIN:
        print("O LS Cleaner funciona somente no Windows.")
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    m.iniciar()
    app = wx.App(False)
    Janela().Show()
    app.MainLoop()


if __name__ == "__main__":
    main()
