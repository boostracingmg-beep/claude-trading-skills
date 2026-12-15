# Autotrader: ciclo automático de trade (ações EUA, cripto e forex)

App modular que automatiza o ciclo completo de uma operação, da análise até a
liquidação da posição, reunindo o conhecimento das skills deste repositório.
Custo zero: dados do Yahoo Finance, corretora Alpaca (conta paper gratuita) e
painel web local, sem hospedagem paga.

> **Aviso de risco.** Operar ações pode gerar perdas. Backtest não garante lucro
> futuro. O app começa sempre em **simulação (paper)**. Dinheiro real exige
> três travas explícitas (veja "Modo ao vivo"). Isto não é recomendação de
> investimento.

## Mercados

| Mercado | Exemplos (tickers do Yahoo) | Dados (grátis) | Corretora para testar (grátis) |
|---|---|---|---|
| Ações EUA | `AAPL`, `MSFT` | Yahoo Finance | Simulação local ou Alpaca paper |
| Cripto | `BTC-USD`, `ETH-USD`, `SOL-USD` | Yahoo Finance (desde ~2014–2020, conforme a moeda) | Simulação local ou Alpaca paper (cripto incluído) |
| Forex | `EURUSD=X`, `GBPUSD=X`, `AUDUSD=X` | Yahoo Finance | Simulação local, MetaTrader 5 (conta demo) ou OANDA practice |

Edite a lista `universe` no `config.yaml` para escolher os ativos.

- **Cripto** opera 24/7: o ciclo automático roda todos os dias, inclusive fim de
  semana, e as quantidades são fracionadas (ex.: 0,0123 BTC). Fundamentos não se
  aplicam. Na Alpaca, cripto não aceita ordem bracket, então stop e alvo são
  geridos pelo app no ciclo diário.
- **Forex**: só pares cotados em dólar (EURUSD, GBPUSD, AUDUSD, NZDUSD), para o
  lucro e o prejuízo ficarem sempre em US$. **Sem alavancagem**: o tamanho segue
  os mesmos limites de risco das ações, por isso as posições são pequenas.
  Seguindo o guia da skill *forex-trading-expert*, forex exige ganho/risco de
  pelo menos 1:2 e preço acima da nuvem do Ichimoku (Tenkan ≥ Kijun).
- O app nunca opera vendido (short) em nenhum mercado.

## Como funciona

```
dados (Yahoo) → análise → sinal → risco/tamanho → execução → gestão da posição → diário
                 │                   │               │            │
                 ├ tendência SMA50/200 ├ 1% de risco   ├ paper local ├ stop / alvo
                 ├ Fibonacci 38,2–61,8% ├ limites duros ├ Alpaca     ├ break-even em 1R
                 ├ RSI, MACD, ATR      ├ circuit breaker│ (bracket)  ├ trailing ATR
                 └ fundamentos 60%     └ kill switch   │            └ saída por tempo
```

| Etapa | Módulo | Origem no repositório |
|---|---|---|
| Indicadores e Fibonacci | `autotrader/indicators.py`, `fibonacci.py` | technical-analyst, backtesting-trading-strategies |
| Fundamentos de empresa (P/L, ROE, dívida, crescimento, margem, FCF) | `fundamentals.py` | us-stock-analysis, value screeners |
| Macro por moeda (NFP, CPI, juros, PIB, emprego) | `macro.py` | forex-fundamentals-reference |
| Sinal de confluência | `strategy.py` | edge/VCP/PEAD (conceito de setups) |
| Tamanho da posição | `risk.py` | position-sizer |
| Circuit breaker, kill switch, limites | `risk.py` | drawdown-circuit-breaker, llm-trading-agent-security |
| Execução | `brokers/paper.py`, `brokers/alpaca.py` | portfolio-manager (Alpaca) |
| Gestão da saída | `positions.py` | exit-manager |
| Diário | `journal.py` (SQLite) | trader-memory-core |
| Backtest de 15 anos | `backtest.py` | backtest-expert, backtesting-trading-strategies |
| Painel para celular | `report.py`, `cli.py serve` | design-mobile-apps (método, sem a API paga) |

### Regra de entrada (compra, só comprado)

**Peso: análise fundamentalista 60% e análise gráfica 40%.**
`score = 0,6 × fundamentalista + 0,4 × gráfico` (ajuste em `fundamental_weight`).

| Mercado | O que forma a nota fundamentalista (0–100, 50 = neutro) |
|---|---|
| Ações | 60% qualidade da empresa (P/L, ROE, dívida, crescimento, margem, FCF) + 40% macro dos EUA (crescimento, emprego, inflação cedendo, juros caindo) |
| Cripto | Liquidez em dólar: juros do Fed caindo (45%), inflação cedendo (25%), crescimento (15%), dólar fraco (15%) |
| Forex (XXXUSD) | Diferencial macro entre as duas moedas: juros (35%), inflação (25%), crescimento (20%), emprego (20%) de cada uma |

Os indicadores de cada moeda seguem a skill *forex-fundamentals-reference*: para o
USD, payroll (NFP), CPI, juros do Fed, vendas no varejo, produção industrial e
desemprego; para EUR, GBP, AUD e NZD, juros do banco central, CPI, PIB e
desemprego. Os dados vêm do FRED (Federal Reserve de St. Louis), grátis e sem
chave. Moedas sem dados configurados (JPY, CHF, CAD) ficam sem nota e não operam.

Todas as condições abaixo precisam ser verdadeiras no fechamento do dia:

0. **Fundamentos:** nota fundamentalista ≥ 50. Sem dado fundamentalista, não compra.
1. **Tendência:** preço acima da SMA200 e SMA50 acima da SMA200.
2. **Fibonacci:** a última perna (60 pregões) é de alta; o candle tocou a zona
   de 38,2%–61,8% de retração e fechou acima de 61,8%.
3. **Confirmação:** candle de alta (fecha acima da abertura e do dia anterior).
   RSI, MACD e Bollinger são confluências fracas e opcionais (0,5 cada), nunca
   obrigatórias (`weak_indicators: true`, padrão desde 15/12/2026).
4. **Relação ganho/risco** de pelo menos 1,5, com stop abaixo de 78,6% (menos
   meio ATR) e alvo na extensão de 261,8%.
5. **Score combinado** ≥ 60 (a parte gráfica soma tendência 35 + Fibonacci 35 +
   momento 30).
6. **Confluências:** pelo menos 5 de 9,5 (`min_confluences`).

### Confluências decidem o tamanho do lote

Cada fator que aponta para compra soma pontos. Os fundamentos valem mais:

| Confluência | Pontos |
|---|---|
| Fundamentos positivos (nota ≥ 50) | 2 |
| Fundamentos fortes (nota ≥ 70) | +1 |
| Tendência de alta (preço e SMA50 acima da SMA200) | 1 |
| SMA200 subindo | 1 |
| Repique na zona de Fibonacci | 1 |
| Candle de alta | 1 |
| Preço acima da nuvem Ichimoku | 1 |
| RSI entre 35 e 70 (fraca) | 0,5 |
| MACD subindo (fraca) | 0,5 |
| Preço na metade de baixo da Bollinger (fraca) | 0,5 |
| **Total possível** | **9,5** |

Risco por operação = risco base (1%) × multiplicador:

| Confluências | Multiplicador | Risco no stop |
|---|---|---|
| até 4 | não opera | 0 |
| 5 | 0,5× | 0,5% |
| 6 | 0,75× | 0,75% |
| 7 | 1,0× | 1,0% |
| 8 | 1,25× | 1,25% |
| 9 | 1,5× | 1,5% |

Tetos que nunca são ultrapassados: `max_risk_per_trade_pct` (2%), posição máx.
15% do patrimônio, US$ 5.000 por ordem, 10 ordens/dia e o circuit breaker. Com
vários sinais no mesmo dia, entra primeiro quem tem mais confluências. Ajuste a
tabela em `risk.confluence_risk_multipliers`. O backtest mostra o resultado por
número de confluências, para você conferir se mais confluências realmente
rendem mais antes de aumentar a tabela.

### Ciclo contínuo

Enquanto o app está aberto, ele trabalha sozinho o tempo todo:

- **A cada 5 minutos** (`monitor_interval_min`) confere o preço ao vivo das
  posições abertas. Se o preço cruzar o stop ou o alvo, vende na hora, sem
  esperar o fim do dia. Só confere mercados abertos.
- **Entradas e trailing** usam somente o candle diário já fechado de cada
  mercado, como no backtest de 15 anos. Nunca decide em um candle pela metade.
  - Ações EUA: pregão das 9h30 às 16h de Nova York, seg a sex. O candle fecha às
    16h de NY. Feriados da bolsa não são modelados (o app só não acha candle novo).
  - Cripto: 24 h, todos os dias. O candle diário fecha às 0h UTC (21h de Brasília).
  - Forex: de domingo 22h UTC a sexta 22h UTC. O candle é tratado como fechado
    às 23h UTC.
- O painel mostra quais mercados estão abertos e a hora da última verificação.
- Para voltar ao ciclo de uma vez por dia: `continuous: false` e `auto_run_time`.

Todos os limites de segurança continuam valendo em cada verificação. Se o
computador desligar, o ciclo para; na Alpaca, o stop e o alvo das ações ficam
no servidor da corretora.

### Backtest diário

Todo dia no horário `auto_run_time` (19h), o app roda de novo o backtest de 15 anos com os
dados que acabou de baixar (leva segundos) e mostra no painel o card **Backtest
diário**: CAGR, drawdown, acerto e profit factor de hoje comparados com o dia
anterior. Assim você vê se a estratégia está piorando. O histórico fica em
`state/backtest_history.json` (90 dias). Para desligar: `daily_backtest: false`.
No agendador do Windows, `python -m autotrader run` também roda o backtest
(use `--no-backtest` para pular).

### Vendas (short): só fundamentos + notícias

O gráfico **não** decide uma venda. Ela só abre quando:

| Confluência de venda | Pontos |
|---|---|
| Fundamentos negativos (nota ≤ 35) | 2 |
| Fundamentos muito negativos (≤ 20) | +1 |
| Notícias negativas (nota ≤ 40, pelo menos 3 manchetes) | 1 |
| Notícias muito negativas (≤ 25) | +1 |

É preciso ter fundamentos negativos **e** notícias negativas (3 de 5). O risco é
0,5% com 3 pontos, 0,75% com 4 e 1% com 5. O stop fica 2 ATR acima da entrada
(o gráfico só mede a volatilidade) e o alvo fica 2× essa distância abaixo. Os
mesmos limites, circuit breaker e kill switch valem para as vendas.

- **Notícias:** manchetes do Yahoo Finance (grátis), com uma lista de palavras
  positivas e negativas do mercado. É simples: lê palavras, não entende ironia.
- **Ações:** papel local ou Alpaca (conta margem; só ativos "shortable" e
  "easy to borrow"; sem frações).
- **Forex:** vender o par é natural (papel local, MT5 demo ou OANDA practice).
- **Cripto:** sem venda (a Alpaca não permite short de cripto).
- **Backtest:** as vendas ficam de fora, porque não há arquivo histórico de
  notícias grátis. O resultado delas só vai aparecer na conta de papel.

### Saída

Stop, alvo na extensão de 261,8% de Fibonacci, stop no zero a zero após 2R de
lucro e trailing de 5 ATR a partir do melhor fechamento, sem saída por tempo.
Essas regras deixam as posições correrem mais e foram escolhidas num teste
dentro/fora da amostra (até 2018 x depois), em vez das antigas (alvo 127,2%,
zero a zero em 1R, trailing de 3 ATR, saída em 40 pregões). Na Alpaca a compra
vai como ordem **bracket** (stop e alvo ficam no servidor da corretora, então a
posição continua protegida mesmo se o seu computador desligar).

### Segurança (sempre ativa)

- Risco por operação de 1% do patrimônio (0,5% a 1,5% conforme as confluências,
  nunca acima de 2%); posição máx. 15%; até 6 posições.
- Teto duro por ordem (US$ 5.000) e por dia (10 ordens).
- **Circuit breaker:** perda no dia ≥ 3% ou drawdown ≥ 15% bloqueia novas
  compras até você reiniciar (`release --reset-breaker`).
- **Kill switch:** botão no painel ou `kill --flatten`; zera as posições e bloqueia tudo.
- Saídas nunca são bloqueadas, para que o risco sempre possa ser reduzido.
- Chaves só por variáveis de ambiente, nunca em arquivo.

### Segundo modo: carteira Momentum 12-1 (papel, separada)

Roda ao lado da estratégia principal, numa conta de papel própria (10.000 simulados,
em `state/momentum/`), para as duas nunca brigarem pela mesma posição.

- Uma vez por mês, depois do último pregão do mês, escolhe os ativos com alta nos
  últimos 12 meses (ignorando o último mês) e preço acima da média de 200 dias.
- Fica com os 5 mais fortes, cada um com o mesmo risco (peso inverso à volatilidade),
  no máximo 25% por ativo, mirando 15% de volatilidade ao ano; o resto fica em caixa.
- Sem filtro de fundamentos neste modo (escolha sua). Para exigir fundamentos ≥ 50,
  use `momentum.use_fundamentals: true` no `config.yaml`; para desligar, `enabled: false`.
- Vende antes de comprar. O kill switch zera esta carteira também; o circuit breaker
  bloqueia compras, nunca vendas.
- Aparece no painel no card "Carteira Momentum" e no ranking de estratégias.
- Fora da amostra (2018 em diante, 14 ativos): CAGR ~10%, Sharpe ~0,70, queda máxima
  ~20%. Segurar todos os ativos rendeu mais (Sharpe ~0,97) com queda bem maior (~44%).
  Resultado passado não garante resultado futuro.

### Terceiro modo: rompimento de BTC de 24 dias, comprado e vendido (papel)

Conta de papel própria (em `state/crypto_breakout/`), só BTC (escolha sua).
Aqui, e só aqui, a venda é decidida pelo gráfico (escolha sua de 15/12/2026).

- Compra quando o fechamento diário passa a máxima dos 24 dias anteriores, com o preço
  de ontem acima da média de 50 dias. Vende a descoberto quando perde a mínima de 24
  dias com o preço abaixo da média.
- Stop de 3 ATR, alvo de 6× o risco, saída em até 20 dias. Sinal contrário fecha e vira.
- Risco de 1% por operação, no máximo ~1/3 da conta por moeda, sem alavancagem.
- Stop e alvo são conferidos com o preço ao vivo a cada verificação; entradas só no
  candle diário fechado (UTC).
- Daytrade em candles de 1 hora foi testado (368 regras) e perdeu com custos reais.
  No diário, fora da amostra (2022–2026): BTC +16,5%, ETH +8%, SOL +16%, queda máxima
  de até 6%, enquanto segurar perdeu até 95%. Resultado passado não garante futuro.
- Vender cripto a descoberto de verdade exige corretora de derivativos (a Alpaca não
  permite), por isso este modo roda só no papel local.

### Capital único: as 3 estratégias juntas (1/3 cada)

App principal, carteira Momentum e rompimento de BTC usam o mesmo capital
(`allocation.total_capital`, padrão 30.000 simulados), um terço para cada. Cada uma
opera só a sua fatia, com os próprios limites e sem alavancagem; juntas nunca passam
do total. O kill switch para as três. O painel mostra o total e cada fatia no card
"Capital único". Ao mudar o capital, as contas de papel são reajustadas (as posições
abertas ficam) e a base de queda máxima recomeça.

Backtest 2015–2026 (desde que há BTC), fatias rebalanceadas todo mês: +208%, 10,3% ao
ano, queda máxima -11,2%, melhor retorno por risco do que qualquer uma sozinha (o
rompimento de BTC não se move junto com as outras). Em 2025 + 2026: -2% (o app
principal sozinho: -11%). Resultado passado não garante resultado futuro.

Com corretora real (Alpaca) o app principal usa o saldo da conta da corretora, não a
fatia; a Momentum e o BTC continuam no papel local.

### Índices da B3 (ligados a seu pedido)

O app aceita ETFs de índice da B3: `BOVA11.SA` (Ibovespa), `SMAL11.SA` (small caps) e
`DIVO11.SA` (dividendos). Os preços são convertidos de real para dólar com o `BRL=X`
para a conta toda ficar em dólar; o horário é o de São Paulo (10h–17h, candle fechado
depois das 18h); as ordens são sempre no papel local (a Alpaca não opera B3). Os
fundamentos usam a taxa de juros do Brasil (proxy da Selic), inflação e produção
industrial do FRED (as duas últimas param de atualizar em 2024–2025).

Backtest 2008–2026 em dólar: com a B3, o app principal piorou (Sharpe 0,75 → 0,61,
queda máxima -13,9% → -19,7%) e a carteira das 3 estratégias também (1,19 → 1,12).
Em dólar, os ETFs renderam só 1% a 3% ao ano desde 2008, porque o real se
desvalorizou. Mesmo assim estão na lista padrão porque você pediu; para desligar,
tire as três linhas `.SA` de `universe` no `config.yaml`.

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
novos sinais, em simulação) e **Backtest de 15 anos** (gera o relatório). O link **📊 Ver gráficos ao vivo** (ou "Gráficos" no menu de baixo) abre o
gráfico de qualquer ativo da lista com os indicadores da estratégia: candles,
SMA50/SMA200, níveis de Fibonacci (zona 38,2–61,8% e alvo 127,2%), Ichimoku
(forex), RSI, MACD, linhas de entrada/stop/alvo da posição aberta e as setas de
compra e venda. O preço atualiza a cada 15 segundos (dados do Yahoo, que podem
ter atraso) e dá para ver em diário, 1 hora ou 15 minutos. O sinal da estratégia
vale só para o diário. Biblioteca de gráficos: TradingView Lightweight Charts™
(grátis, Apache 2.0, já incluída na pasta).

Com o app aberto, o **ciclo do dia roda sozinho** às 19h (todos os dias se
houver cripto na lista; senão, de segunda a sexta)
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

## Versão para clientes (licença, termos e ajustes)

Cada cliente instala o app no próprio PC e liga a **própria** conta na corretora. O vendedor
não toca no dinheiro nem nas chaves do cliente.

- **Primeiro uso:** o cliente lê e aceita os termos de uso (risco, não é recomendação).
- **Ajustes (⚙️):** o cliente escolhe simulação, Alpaca de teste ou Alpaca real, cola as chaves
  e define o capital. O app testa a conexão antes de salvar. O modo real só liga digitando
  `OPERAR COM DINHEIRO REAL`. As chaves ficam em `state/secrets.env`, só naquele PC.
  Hoje só o app principal opera na corretora; Momentum e Rompimento BTC seguem simulados.
- **Licença mensal (sem servidor, custo zero):** assinatura Ed25519 verificada no PC do cliente.
  Sem licença válida o app mantém stops e alvos, mas não abre operações novas.

Para o vendedor (uma vez):

```bash
python -m autotrader license-keygen --out "C:/pasta-segura"     # cria a chave PRIVADA e instala a pública
python -m autotrader license-issue --key "C:/pasta-segura/autotrader_licenca_PRIVADA.pem" --client "Nome do cliente" --days 31
```

Distribua a pasta do app **com** `autotrader/license_pubkey.txt` e **sem** a chave privada.
Sem o arquivo da chave pública, a cópia não exige licença (é o caso da sua cópia pessoal).
Antes de vender, confirme com um advogado as regras da CVM (gestão de carteira, Resolução 21;
analista e copytrade, Resolução 20 e ofício-circular 3/2025/SIN).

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
3. No `config.yaml`: `broker: {name: alpaca, mode: paper}`. Cripto vai junto
   para a Alpaca (`crypto: same`).

## Forex no MetaTrader 5 (conta demo grátis, Windows)

1. Instale o MetaTrader 5 de qualquer corretora que ofereça conta **demo**
   gratuita e abra uma conta demo em dólar (USD).
2. No MT5, ligue o botão **Algo Trading** (sem isso toda ordem volta com erro 10027).
3. Deixe o MT5 aberto e logado. No `config.yaml`: `broker: {forex: mt5}`. Se a
   corretora usa sufixo no nome (ex.: `EURUSD.m`), preencha `mt5_symbol_suffix`.
4. O app só aceita conta **demo** enquanto `mode` for `paper`.

A integração segue as armadilhas listadas na skill *mt5-python-bridge-for-forex-bots*
(himanshuj16/algo-trading-skills, Apache-2.0): lote mínimo e passo lidos da
corretora, modo de preenchimento correto (FOK/IOC), stop e alvo validados antes de
enviar, ordem enviada uma única vez (sem reenvio quando a resposta é ambígua) e
identificação das posições do robô pelo *magic number*.

## Forex na OANDA (practice, grátis)

Crie uma conta practice, gere um token e defina `OANDA_API_TOKEN` e
`OANDA_ACCOUNT_ID` nas variáveis de ambiente. No `config.yaml`: `broker: {forex: oanda}`.

### Modo ao vivo (dinheiro real)

Só depois de meses de paper com resultados consistentes. Exige as três travas:
`broker.mode: live`, `broker.live_enabled: true` e a variável
`AUTOTRADER_ALLOW_LIVE=yes-i-accept-the-risk`. Sem qualquer uma delas o app recusa.

## Limites honestos do backtest

- **Viés de sobrevivência:** a lista atual de ações sobreviveu; perdedoras que
  saíram da bolsa não aparecem.
- **No backtest, a parte fundamentalista é só a macro** (FRED), e cada dado só é
  usado depois da data em que teria sido publicado (≈45 dias para mensais, ≈100
  para trimestrais). O FRED guarda os valores já revisados, o que deixa um viés
  pequeno. Os dados de empresa (P/L, ROE...) só existem "de hoje" de graça, por
  isso ficam de fora do backtest.
- Barras diárias não mostram a ordem dentro do dia: se stop e alvo são tocados
  no mesmo candle, o backtest assume o stop (pessimista).
- Sinal no fechamento, execução na abertura do dia seguinte, com slippage.
- Há um teste automático que garante que mudar o futuro não altera o passado
  (sem *look-ahead*).
- No modo Alpaca, o stop móvel (break-even/trailing) é aplicado pelo app no ciclo
  diário e a venda sai a mercado; na corretora fica o stop inicial da ordem
  bracket como proteção. O preço real de saída pode diferir do backtest.
- Cripto tem menos de 15 anos de histórico no Yahoo (BTC desde 2014, outras
  moedas bem menos); o backtest usa o que existir para cada ativo.
- Poucas operações (< 30) não têm valor estatístico; o relatório avisa.

## Testes

```bash
pip install pytest
python -m pytest -q tests
```
