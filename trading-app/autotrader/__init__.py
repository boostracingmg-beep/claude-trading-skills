"""autotrader: modular, paper-first automated trading app for US stocks.

Pipeline: data -> analysis (technical, Fibonacci, fundamentals) -> signal
-> risk/position sizing -> execution -> position management -> journal.

Trading involves risk of loss. Backtest results do not guarantee future
returns. The app defaults to paper trading; live trading needs explicit opt-in.
"""

__version__ = "0.1.0"
