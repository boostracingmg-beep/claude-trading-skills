# Autotrader: ciclo automático de trade (ações EUA)

App modular que automatiza o ciclo completo de uma operação, da análise até a
liquidação da posição, reunindo o conhecimento das skills deste repositório.
Custo zero: dados do Yahoo Finance, corretora Alpaca (conta paper gratuita) e
painel web local, sem hospedagem paga.

> **Aviso de risco.** Operar ações pode gerar perdas. Backtest não garante lucro
> futuro. O app começa sempre em **simulação (paper)**. Dinheiro real exige
> três travas explícitas (veja "Modo ao vivo"). Isto não é recomendação de
> investimento.

## Como funciona

```
dados (Yahoo) → análise → sinal → risco/tamanho → execução → gestão da posição → diário
                 │                   │               │            │
                 ├ tendência SMA50/200 ├ 1% de risco   ├ paper local ├ stop / alvo
                 ├ Fibonacci 38,2–61,8% ├ limites duros ├ Alpaca     ├ break-even em 1R
                 ├ RSI, MACD, ATR      ├ circuit breaker│ (bracket)  ├ trailing ATR
                 └ fundamentos (ao vivo)└ kill switch   │            └ saída por tempo
```

| Etapa | Módulo | Origem no repositório |
|---|---|---|
| Indicadores e Fibonacci | `autotrader/indicators.py`, `fibonacci.py` | technical-analyst, backtesting-trading-strategies |
| Fundamentos (P/L, ROE, dívida, crescimento, margem, FCF) | `fundamentals.py` | us-stock-analysis, value screeners |
| Sinal de confluência | `strategy.py` | edge/VCP/PEAD (conceito de setups) |
| Tamanho da posição | `risk.py` | position-sizer |
| Circuit breaker, kill switch, limites | `risk.py` | drawdown-circuit-breaker, llm-trading-agent-security |
| Execução | `brokers/paper.py`, `brokers/alpaca.py` | portfolio-manager (Alpaca) |
| Gestão da saída | `positions.py` | exit-manager |
| Diário | `journal.py` (SQLite) | trader-memory-core |
| Backtest de 15 anos | `backtest.py` | backtest-expert, backtesting-trading-strategies |
| Painel para celular | `report.py`, `cli.py serve` | design-mobile-apps (método, sem a API paga) |

### Regra de entrada (compra, só comprado)

Todas precisam ser verdadeiras no fechamento do dia:

1. **Tendência:** preço acima da SMA200 e SMA50 acima da SMA200.
2. **Fibonacci:** a última perna (60 pregões) é de alta; o candle tocou a zona
   de 38,2%–61,8% de retração e fechou acima de 61,8%.
3. **Confirmação:** candle de alta (fecha acima da abertura e do dia anterior) e
   RSI entre 35 e 70.
4. **Relação ganho/risco** de pelo menos 1,5, com stop abaixo de 78,6% (menos
   meio ATR) e alvo na extensão de 127,2%.
5. **Score** ≥ 65 (tendência 35 + Fibonacci 35 + momento 30; nas operações
   reais os fundamentos pesam 20%). Fundamentos fracos (< 40) bloqueiam a compra.

### Saída

Stop, alvo, stop no zero a zero após 1R de lucro, trailing de 3 ATR a partir da
maior máxima de fechamento e saída por tempo (40 pregões). Na Alpaca a compra
vai como ordem **bracket** (stop e alvo ficam no servidor da corretora, então a
posição continua protegida mesmo se o seu computador desligar).

### Segurança (sempre ativa)

- Risco por operação de 1% do patrimônio; posição máx. 15%; até 6 posições.
- Teto duro por ordem (US$ 5.000) e por dia (10 ordens).
- **Circuit breaker:** perda no dia ≥ 3% ou drawdown ≥ 15% bloqueia novas
  compras até você reiniciar (`release --reset-breaker`).
- **Kill switch:** botão no painel ou `kill --flatten`; zera as posições e bloqueia tudo.
- Saídas nunca são bloqueadas, para que o risco sempre possa ser reduzido.
- Chaves só por variáveis de ambiente, nunca em arquivo.

## Abrir com um clique

**Windows**

1. Baixe a pasta `trading-app` (veja "Download" abaixo) e coloque onde quiser,
   por exemplo em Documentos.
2. Dê dois cliques em **`Abrir Autotrader.bat`**.
   - Na primeira vez ele instala o que falta (o Python gratuito, se você não
     tiver, e as bibliotecas) e cria o atalho **Autotrader** na Área de Trabalho.
     Leva de 1 a 3 minutos.
   - Se o Windows mostrar "O Windows protegeu o computador", clique em
     **Mais informações → Executar assim mesmo** (o arquivo é um script de texto,
     pode abrir no Bloco de Notas para conferir).
3. O painel abre sozinho no navegador. Daí em diante é só clicar no atalho
   **Autotrader** da Área de Trabalho.

**macOS:** dois cliques em `Abrir Autotrader.command` (na primeira vez, botão
direito → Abrir). **Linux:** `./abrir-autotrader.sh`.

No painel há três botões: **Analisar mercado agora** (só mostra os sinais, não
envia ordens), **Executar ciclo do dia** (vende o que bateu stop/alvo e compra os
novos sinais, em simulação) e **Backtest de 15 anos** (gera o relatório). Com o app aberto, o **ciclo do dia roda sozinho** de segunda a sexta às 19h
(horário do seu computador, depois do fechamento de Nova York; mude em
`auto_run_time` no `config.yaml`). O botão
vermelho **KILL SWITCH** para tudo e zera as posições. Para encerrar o app, feche
a janela preta.

### Download

Depois que o PR for aprovado: na página do repositório no GitHub, botão verde
**Code → Download ZIP**, extraia e abra a pasta `trading-app`.

### Instalação manual (opcional, para quem usa terminal)

```bash
cd trading-app
python3 -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp config.example.yaml config.yaml
```

## Uso pela linha de comando (opcional)

```bash
python -m autotrader --config config.yaml backtest --years 15
python -m autotrader --config config.yaml scan
python -m autotrader --config config.yaml run
python -m autotrader --config config.yaml serve --open   # o mesmo painel do clique
python -m autotrader --config config.yaml kill --flatten
python -m autotrader --config config.yaml release --reset-breaker
```

### Rodar todo dia sem deixar o app aberto (opcional)

Rode `run` uma vez por dia, depois do fechamento de Nova York. O pregão fecha às
17h ou 18h de Brasília, conforme o horário de verão americano; 19h serve o ano todo.

- Linux/macOS (cron): `0 19 * * 1-5 cd /caminho/trading-app && .venv/bin/python -m autotrader --config config.yaml run`
- Windows: Agendador de Tarefas, ação `python -m autotrader --config config.yaml run`, dias úteis.

## Alpaca paper (grátis)

1. Crie conta em https://alpaca.markets e gere chaves **Paper Trading**.
2. Defina as variáveis de ambiente (não salve em arquivo do repositório):
   ```bash
   export ALPACA_API_KEY=...
   export ALPACA_SECRET_KEY=...
   ```
3. No `config.yaml`: `broker: {name: alpaca, mode: paper}`.

### Modo ao vivo (dinheiro real)

Só depois de meses de paper com resultados consistentes. Exige as três travas:
`broker.mode: live`, `broker.live_enabled: true` e a variável
`AUTOTRADER_ALLOW_LIVE=yes-i-accept-the-risk`. Sem qualquer uma delas o app recusa.

## Limites honestos do backtest

- **Viés de sobrevivência:** a lista atual de ações sobreviveu; perdedoras que
  saíram da bolsa não aparecem.
- **Fundamentos não entram no backtest**, porque dados históricos "no ponto do
  tempo" não são gratuitos; usar os de hoje no passado seria trapaça.
- Barras diárias não mostram a ordem dentro do dia: se stop e alvo são tocados
  no mesmo candle, o backtest assume o stop (pessimista).
- Sinal no fechamento, execução na abertura do dia seguinte, com slippage.
- Há um teste automático que garante que mudar o futuro não altera o passado
  (sem *look-ahead*).
- No modo Alpaca, o stop móvel (break-even/trailing) é aplicado pelo app no ciclo
  diário e a venda sai a mercado; na corretora fica o stop inicial da ordem
  bracket como proteção. O preço real de saída pode diferir do backtest.
- Poucas operações (< 30) não têm valor estatístico; o relatório avisa.

## Testes

```bash
pip install pytest
python -m pytest -q tests
```
