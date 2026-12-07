# -*- coding: utf-8 -*-
"""Fala mensagens pelo leitor de telas (NVDA ou JAWS), se houver um ativo.
Sem leitor de telas, nao fala nada (nunca usa a voz do Windows sozinha)."""

_saidas = None


def _carregar():
    global _saidas
    if _saidas is not None:
        return
    _saidas = []
    try:
        from accessible_output2.outputs import nvda, jaws
    except Exception:
        return
    for modulo, nomes in ((nvda, ("NVDA",)), (jaws, ("Jaws", "JAWS"))):
        for nome in nomes:
            cls = getattr(modulo, nome, None)
            if cls:
                try:
                    _saidas.append(cls())
                except Exception:
                    pass
                break


def falar(texto, interromper=False):
    """Retorna True se algum leitor de telas falou."""
    try:
        _carregar()
    except Exception:
        return False
    for saida in _saidas:
        try:
            if saida.is_active():
                saida.speak(texto, interrupt=interromper)
                return True
        except Exception:
            continue
    return False
