# The silver and palladium boards

Two lean dashboards built the same way as the [gold board](https://nikwall.github.io/gold-board/): one for silver, one for palladium. Each has three tabs.

- **Now**: the price with the board's own one-year forecast and its bands in one chart. Gold, the MSCI World index and the US 10-year yield appear as light reference lines with their own outlooks. Published forecasts sit on the same chart. Below the chart come the drivers, with their trajectories and published paths, then a short summary and the forecast scores.
- **Drivers**: geopolitics, policy and market drivers, each with a long chart, the rule that marks it, its data source, and cards for the policy decisions and events that matter.
- **Research**: what economics and finance research says about forecasting these metals, how the board forecasts and scores itself, how each metal is linked to gold, and summaries of the papers.

Not investment advice.

## How it works

A static site with no build step: `silver/` and `palladium/` are two installable apps that share `css/`, `js/` and `fonts/`. A Python pipeline (`pipeline/update.py`) runs on GitHub Actions every three hours on weekdays and writes `data/silver/board.json` and `data/palladium/board.json`. Raw series stay in an Actions cache and are never committed; only derived figures are published.

### The forecasts

Every trading day the board turns the last settled close into a full distribution for the price in one week, one month and one year. It logs these in `data/<metal>/forecasts.json` before the outcome is known and scores them by the log score when the date arrives. The model is the gold board's: Student-t tails, volatility that blends recent and option-implied volatility (silver only; no free implied volatility exists for palladium) and reverts to the long-run level, and a drift of the Treasury bill plus a small lean with the 12-month trend. Two benchmarks are scored the same way: futures and options, and a random walk. The parameters were fixed on 10 December 2026, before the backtest (2006 onward) was run. Three challengers from the research runs are logged from that day only, with no backtest: fat tails at every horizon, a HAR volatility model, and, for silver, a slow pull of the gold/silver ratio. The log is append-only.

### Data

All free and public: CME and Cboe prices via Yahoo Finance, US Treasury yield curves, the Federal Reserve's broad dollar index and FOMC projections, the Philadelphia Fed's Survey of Professional Forecasters, the geopolitical risk and trade policy uncertainty indices of Caldara, Iacoviello and co-authors, CFTC Commitments of Traders, CME depository statistics and BEA vehicle sales. Gold's outlook comes from the gold board. The published forecasts in `data/static/targets.json` were each checked against the article cited.

## Run locally

```
pip install -r pipeline/requirements.txt
python pipeline/update.py            # fetch and build both boards
python pipeline/update.py --offline  # rebuild from the local cache
python -m http.server 8813           # then open http://localhost:8813/silver/
```
