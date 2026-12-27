# LS Cleaner

Limpador de disco seguro, gratuito e acessível para Windows.

Feito por Leandro Souza para quem quer um computador limpo sem
correr riscos: sem propaganda, sem "otimizadores" milagrosos e sem mexer no
que não deve. Todo o programa foi pensado para funcionar bem com leitores de
tela (NVDA e JAWS).

O código fica aberto aqui para que qualquer pessoa possa conferir exatamente
o que o LS Cleaner faz no seu computador.

Página do programa, com o instalador: https://leandross.com.br/programas/ls-cleaner/

## Princípios de segurança

- Não faz "limpeza do registro" do Windows.
- Arquivos do usuário vão para a Lixeira, e não são apagados direto.
- Nunca entra em atalhos de pasta (junções e links simbólicos), para não
  apagar nada fora do lugar certo.
- Sempre que existe, usa a ferramenta oficial do próprio Windows (Limpeza de
  Disco, DISM, powercfg, ipconfig).
- Itens que têm algum efeito colateral vêm desmarcados e explicam o efeito.
- No desinstalador, as sobras no registro só são removidas quando têm relação
  certa com o programa desinstalado, e uma cópia (.reg) é salva antes.
- Grava um registro de tudo o que foi feito.

## Arquivos

- `ls_cleaner.py`: a janela principal.
- `motor.py`: o motor de limpeza (o que é analisado e apagado, e como).
- `ferramentas.py`: as ferramentas (programas que iniciam, analisador de disco,
  duplicados, hibernação, armazenamento reservado, BitLocker, histórico do
  Executar, limpeza agendada e outras).
- `desinstalador.py` e `desinstalador_motor.py`: o desinstalador de programas,
  com a busca de sobras.
- `leitor.py`: a fala pelo leitor de telas.
- `gerar.bat`: o gerador, que instala as bibliotecas e compila.
- `ls_cleaner.iss`: o instalador do Inno Setup.
- `LEIA-ME.txt`: a explicação completa de todos os itens de limpeza e
  ferramentas.

## Como compilar

1. Instale o Python 3 (marque "Add Python to PATH") e, se quiser o instalador,
   o Inno Setup 6.
2. Execute `gerar.bat`.

Ele instala as bibliotecas, compila o programa em código de máquina com o
Nuitka e gera o instalador na pasta `instalador`. Se o computador
tiver o compilador C++ da Microsoft, o Nuitka usa ele; se não tiver, baixa
sozinho o compilador Zig.

## Licença

GNU General Public License, versão 3 (GPL-3.0). Veja o arquivo `LICENSE`.
Você pode usar, estudar, modificar e distribuir, desde que as versões
modificadas continuem com o código aberto e com a mesma licença.

## Colabore

O LS Cleaner é gratuito e não tem propaganda. Se ele foi útil para você,
considere colaborar com o desenvolvedor:
https://leandross.com.br/colabore/
