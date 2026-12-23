import { ReactNode } from "react";
import { useUi } from "../stores/ui";
import { Language } from "../i18n";
import { Concepts } from "./Concepts";

/**
 * Per-module explanations rendered by <ModuleGuide/> at the bottom of each
 * page. Plain JSX — no markdown pipeline. Keep entries short: what the module
 * is for, how to read it, and the concepts it leans on.
 */

export interface GuideContent {
  title: string;
  body: ReactNode;
}

export const GUIDES_EN: Record<string, GuideContent> = {
  overview: {
    title: "Overview",
    body: (
      <>
        <p>
          The Overview is the morning cockpit: broad-market health at the top (index ETFs with
          20-day trend, VIX, treasury yields), your portfolio's live risk profile in the middle,
          and sector rotation plus the AI daily brief below. Green/red trend chips on the stat
          cards show 20-day change; the risk grid highlights any metric that breaches its limit.
        </p>
        <p>
          The equity chart tracks your account value from the 60-second risk-monitor snapshots,
          and the allocation donut shows how capital is spread across open positions. Below that,
          the Reddit hot-picks heatmap sits next to the sector rotation bars — buzz on the left,
          where the money is actually rotating on the right. Sector bars rank the 11 SPDR sector
          ETFs by 20-day change, with a legend below mapping each ticker to its sector name; click
          a bar or a heatmap tile to open that symbol.
        </p>
        <Concepts items={[
          ["VIX", "the market's 30-day implied-volatility gauge; readings above ~25 flag stress"],
          ["Yield Curve", "2Y/10Y/30Y treasury rates; inversions and rapid moves shift the regime"],
          ["VaR / CVaR", "estimated 1-day loss at 95% confidence, and the average loss beyond it"],
          ["Reddit Hot Picks", "top symbols by mention count on Reddit; tile color scales with buzz intensity, not sentiment direction"],
          ["Daily Brief", "AI-generated market summary regenerated on demand or each morning"],
        ]} />
      </>
    ),
  },
  easy: {
    title: "Easy Mode",
    body: (
      <>
        <p>
          Easy Mode is the beginner view: add any US stock by its ticker and get the four
          numbers that matter most, explained in plain language. The floor (support) and
          ceiling (resistance) come from the last month of daily prices using the classic
          pivot-point formula, and the target projects the same range above the ceiling.
        </p>
        <p>
          The range bar shows where today&rsquo;s price sits between floor and target — near
          the floor is historically where buyers stepped in; near the ceiling is where rallies
          stalled. These are reference points, not predictions: prices can and do break through
          both. Nothing here is financial advice.
        </p>
        <Concepts items={[
          ["Ticker", "the short code that identifies a stock, e.g. AAPL for Apple"],
          ["Support (Floor)", "a price area where falling stopped before — buyers stepped in"],
          ["Resistance (Ceiling)", "a price area where rising stalled before — sellers appeared"],
          ["Target", "a common next goal if the price breaks above its ceiling"],
        ]} />
      </>
    ),
  },
  watchlist: {
    title: "Watchlist",
    body: (
      <>
        <p>
          Watchlists are personal symbol lists saved to your account, so they survive a browser
          data wipe or a switch to a new device. Each row streams live bid/ask from the quote
          websocket and shows the symbol's composite score from the screener. Use multiple lists
          to separate universes (e.g. core holdings vs. candidates).
        </p>
        <p>
          Alerts are one-shot: the server evaluates price/score conditions every 5 minutes during
          market hours, and a triggered alert deactivates after firing. Triggered alerts surface
          in the bell menu in the header.
        </p>
        <Concepts items={[
          ["Spread %", "bid/ask gap as a fraction of the midpoint — a quick liquidity check"],
          ["Composite Score", "0–100 blended technical/fundamental rank from the nightly screener"],
          ["One-Shot Alert", "fires once, then stays in the list as a record until deleted"],
        ]} />
      </>
    ),
  },
  scanner: {
    title: "Scanner",
    body: (
      <>
        <p>
          The scanner filters the tracked universe by composite score. The indigo templates
          map to fixed score bands — momentum names (75+), quality watch (60–79), neutral (41–59),
          and weak/avoid (≤40). The amber ones split tonight's 100 best scores by rank instead — top 10
          (ranks 1–10), next 20 (11–30), middle 40 (31–70), bottom 30 (71–100) — so they still
          return names when no score reaches a fixed band.
          Or set custom bounds with the sliders. Results are sortable; click a
          symbol to open its detail page.
        </p>
        <p>
          The current market regime is shown next to the results: score interpretation should be
          stricter in risk-off regimes.
        </p>
        <Concepts items={[
          ["Composite Score", "0–100 rank refreshed nightly from technicals, momentum, and fundamentals"],
          ["Market Regime", "bull / bear / chop classification of the broad market backdrop"],
          ["Scan Template", "a saved set of score bounds and limits for one-click scans"],
        ]} />
      </>
    ),
  },
  trade: {
    title: "Trade",
    body: (
      <>
        <p>
          Manual order entry, submitted through the same risk gate as automated strategies —
          position sizing, stop-loss/take-profit, and every risk check apply here too. A rejected
          order lists which checks failed instead of a generic error. Orders are long-only market
          or limit entries; entry price, stop loss, take profit, and qty all prefill once a valid
          symbol is entered — qty from the same risk-per-trade sizing as automated strategies —
          and stay editable, but qty is required.
        </p>
        <p>
          Open positions closes are separate from exits: a bracket order's stop-loss or
          take-profit leg fills automatically at the broker, or you can force-close one position
          here at market (click twice to confirm) without touching anything else.
        </p>
        <Concepts items={[
          ["Bracket Order", "one entry order with an attached stop-loss and take-profit leg"],
          ["Fixed-Fractional Sizing", "position size derived from account equity and stop distance"],
          ["Risk Gate", "the pre-trade checklist — position size, sector exposure, volatility, etc."],
        ]} />
      </>
    ),
  },
  portfolio: {
    title: "Portfolio",
    body: (
      <>
        <p>
          Everything about current holdings: positions and P&amp;L from the broker, allocation,
          the risk snapshot with circuit-breaker status, and the order audit trail. The
          performance chart normalizes your equity and SPY to 100 at the window start so relative
          performance is directly readable.
        </p>
        <p>
          Stress tests replay historical crisis shocks (2008, COVID, 2022 rates, dot-com) against
          current holdings using each position's beta. Hedge recommendations ask the AI layer to
          size protective puts, index put spreads, and volatility hedges against the live risk
          snapshot.
        </p>
        <Concepts items={[
          ["Base-100", "both series indexed to 100 at the first data point, so % paths compare directly"],
          ["Beta", "sensitivity to index moves; a 2.0-beta position moves ~2× the index shock"],
          ["Circuit Breaker", "automation halt tripped by daily-loss or drawdown limits"],
          ["Paper Mode", "orders route to the broker's simulated account, not real money"],
        ]} />
      </>
    ),
  },
  stock: {
    title: "Stock detail",
    body: (
      <>
        <p>
          Per-symbol research: daily candlesticks with volume and optional EMA 9/21 overlay, the
          last four quarters of fundamentals, recent sentiment readings, and an on-demand AI trade
          setup with entry zone, targets, stop, and key risks.
        </p>
        <p>
          The live bid/ask under the symbol updates from the quote websocket. AI setups are cached
          for an hour — regenerate for a fresh read after news or a big move.
        </p>
        <Concepts items={[
          ["EMA 9/21", "fast/slow exponential moving averages; crossovers gauge short-term trend"],
          ["EPS Beat %", "how far reported earnings exceeded the consensus estimate"],
          ["Sentiment Score", "normalized news/social tone; above 0 is positive, below is negative"],
          ["R/R", "reward-to-risk ratio of the proposed setup (target distance ÷ stop distance)"],
        ]} />
      </>
    ),
  },
  chat: {
    title: "AI chat",
    body: (
      <>
        <p>
          A conversational analyst with live platform context injected server-side each turn —
          current regime, your positions, screener state — so questions like &ldquo;what&rsquo;s
          the setup on NVDA?&rdquo; are answered against real data, not stale training knowledge.
        </p>
        <p>
          History is kept locally in your browser (last 40 messages) and the last 20 turns are
          sent with each request. Treat responses as research assistance, not financial advice.
        </p>
        <Concepts items={[
          ["Context Injection", "the server prepends live market/portfolio data to every prompt"],
          ["Bounded History", "only recent turns are sent, keeping responses fast and focused"],
        ]} />
      </>
    ),
  },
  backtester: {
    title: "Backtester",
    body: (
      <>
        <p>
          Test a strategy against historical data before risking capital: pick a strategy, tune
          its parameters, choose symbols and a date range, and run. Results include the full
          metric grid, equity and drawdown curves, the individual trades, and an optional Monte
          Carlo resampling of the trade sequence.
        </p>
        <p>
          The approval checklist encodes the platform's go-live criteria — a strategy must pass
          every check before automation may run it live. Failing checks are shown in red.
        </p>
        <Concepts items={[
          ["Sharpe / Sortino", "return above the 2-year Treasury yield per unit of volatility; Sortino penalizes only downside volatility. Dividends are not included"],
          ["Max Drawdown", "worst peak-to-trough equity decline over the test"],
          ["Calmar", "CAGR divided by max drawdown — return earned per unit of pain"],
          ["Monte Carlo", "reshuffles trade order many times to bound the range of likely outcomes"],
          ["Alpha", "return in excess of the SPY benchmark over the same window"],
          ["Walk-Forward", "repeated out-of-sample testing to guard against overfitting"],
        ]} />
      </>
    ),
  },
  automation: {
    title: "Automation",
    body: (
      <>
        <p>
          The control room for automated execution. The banner shows circuit-breaker state:
          automation halts automatically when the daily-loss or drawdown limit trips, and can be
          paused or resumed manually here. Risk limits are read-only in the UI — they change only
          via server configuration.
        </p>
        <p>
          The "When does automation place a trade?" panel is the source of truth for entry and
          exit conditions — see it for the full auto-buy checklist (opt-in toggle, paper mode, AI
          setup score/confidence, all 13 risk checks) and auto-sell triggers (bracket take-profit
          and stop-loss legs, plus the daily-loss and drawdown circuit breakers, which force-close
          every position). There is no other automated sell signal — every exit is one of those
          four. The Auto-buy button in that panel's header flips the same switch as the
          default toggle in Settings, live, with no restart — the daily AI-setup task still
          refuses to run outside paper mode regardless of this setting.
        </p>
        <p>
          The manual override closes every open position at market and halts automation; it
          requires typing the confirmation phrase. The orders table groups the audit trail by
          strategy, and each row's Source column shows whether it was placed by automation or a
          person.
        </p>
        <Concepts items={[
          ["Circuit Breaker", "automatic halt (and force-flatten) on daily-loss or drawdown-from-peak breaches"],
          ["Bracket Order", "an entry order with attached take-profit and stop-loss legs, submitted together"],
          ["Composite Score", "nightly technical/fundamental score; only symbols above 75 qualify for an AI setup"],
          ["Audit Trail", "every order the platform submitted, with fills and status"],
          ["Paper / Live", "simulated vs. real-money execution mode per order"],
          ["Buying Power", "capital available for new positions, including margin"],
        ]} />
      </>
    ),
  },
  journal: {
    title: "Journal",
    body: (
      <>
        <p>
          Closed round-trips are journaled automatically from the execution audit trail (within a
          few minutes of a sell filling, nightly, or via Sync now). The stat row summarizes your edge: win rate, profit factor, and
          expectancy per trade. Slice P&amp;L by strategy, symbol, regime, and more to find where
          returns actually come from.
        </p>
        <p>
          The edge report flags cohorts that deviate statistically from your base rate — real
          edges and real leaks. Wash-sale detection lists 30-day loss/repurchase windows and
          exports an estimated Form 8949 CSV (not for filing). Per-trade AI post-mortems and the weekly digest turn
          the raw record into review notes.
        </p>
        <Concepts items={[
          ["Profit Factor", "gross wins ÷ gross losses; above 1.5 is generally healthy"],
          ["Expectancy", "average P&L per trade — your edge expressed in dollars"],
          ["Wash Sale", "a loss disallowed for taxes when the symbol is repurchased within 30 days"],
          ["Post-Mortem", "AI review of a single closed trade using its full context"],
        ]} />
      </>
    ),
  },
  noobMode: {
    title: "Noob Mode",
    body: (
      <>
        <p>
          A fully hands-off way to run the platform's own nightly AI trade-setup pipeline against
          a small, separately configured amount — not a distinct strategy. Set an amount, a risk
          tier, and a holding horizon on this page, then flip the toggle on; background tasks
          place entries and force-close them per your chosen horizon.
        </p>
        <p>
          "Day trade" horizon enters at the market open off the prior night's AI analysis, not
          live intraday scanning. Each risk tier also carries its own daily-loss cool-down —
          separate from, and additive to, the account-wide circuit breaker on the Automation page
          — that pauses noob mode for the rest of the session if losses on your configured amount
          cross the tier's threshold. This only ever runs in paper trading mode.
        </p>
        <Concepts items={[
          ["Risk Tier", "Cautious/Balanced/Aggressive — sets position sizing and the daily-loss cool-down threshold (-2%/-3%/-5%)"],
          ["Horizon", "day/week/month — how long a noob-mode position is held before being force-closed"],
          ["Cool-down", "a same-day pause on noob mode once its loss threshold is crossed, separate from the account-wide circuit breaker"],
        ]} />
      </>
    ),
  },
};

export const GUIDES_ZH_TW: Record<string, GuideContent> = {
  overview: {
    title: "總覽",
    body: (
      <>
        <p>
          總覽是每天開盤前的駕駛艙：最上方是大盤健康度（指數 ETF 的 20 日趨勢、VIX、公債殖利率），
          中間是投資組合即時風險概況，下方則是類股輪動與 AI 每日簡報。統計卡片上的綠／紅趨勢標籤顯示 20 日漲跌，
          風險格線會標出任何超出限制的指標。
        </p>
        <p>
          權益曲線根據每 60 秒一次的風險監控快照追蹤帳戶淨值，資產配置圓餅圖則顯示資金在各持倉間的分佈。
          下方的 Reddit 熱門股熱力圖與類股輪動長條圖並排——左邊看討論熱度，右邊看資金實際流向哪裡。
          類股長條依 20 日漲跌幅為 11 檔 SPDR 類股 ETF 排序，下方圖例對照每個代號所屬的產業；
          點擊長條或熱力圖方塊即可開啟該股票。
        </p>
        <Concepts items={[
          ["VIX", "大盤 30 天隱含波動率指標，讀數超過約 25 時代表市場緊張"],
          ["殖利率曲線", "2 年／10 年／30 年公債利率；倒掛或快速變動會改變市場氛圍判斷"],
          ["VaR／CVaR", "95% 信心水準下的預估單日虧損，以及超過該水準時的平均虧損"],
          ["Reddit 熱門股", "依 Reddit 提及次數排名的熱門股；方塊顏色代表討論熱度，不代表看多或看空"],
          ["每日簡報", "AI 產生的大盤摘要，每天早上或手動更新時重新產生"],
        ]} />
      </>
    ),
  },
  easy: {
    title: "簡易模式",
    body: (
      <>
        <p>
          簡易模式是給新手的入門畫面：輸入任一美股代號，就能看到四個最重要的數字，並以白話說明。
          支撐（樓地板）與壓力（天花板）取自最近一個月的日線價格，用經典的樞紐點公式計算，
          目標價則以天花板之上等距的區間推算而出。
        </p>
        <p>
          區間長條顯示今日股價落在樓地板與目標價之間的位置——接近樓地板通常是過去買盤進場的位置，
          接近天花板則是過去反彈受阻的位置。這些只是參考點，不是預測：股價仍可能穿越這兩個區間。
          本頁內容不構成投資建議。
        </p>
        <Concepts items={[
          ["股票代號", "用來識別一檔股票的簡短代碼，例如 AAPL 代表蘋果公司"],
          ["支撐（樓地板）", "過去下跌曾在此止穩、買盤進場的價格區域"],
          ["壓力（天花板）", "過去上漲曾在此受阻、賣壓出現的價格區域"],
          ["目標價", "股價突破天花板後，市場常見的下一個參考目標"],
        ]} />
      </>
    ),
  },
  watchlist: {
    title: "自選股",
    body: (
      <>
        <p>
          自選股是儲存在帳戶中的個人股票清單，即使清除瀏覽器資料或換裝置也不會遺失。
          每一列都會透過報價 websocket 即時更新買賣價，並顯示該股票在選股器中的綜合評分。
          可以建立多個清單來區分不同的股票群組（例如核心持股與觀察名單）。
        </p>
        <p>
          提醒是一次性的：伺服器在盤中每 5 分鐘評估一次價格／評分條件，觸發後該提醒就會失效。
          已觸發的提醒會顯示在頁首的通知鈴鐺選單中。
        </p>
        <Concepts items={[
          ["價差百分比", "買賣價差佔中間價的比例——快速判斷流動性好壞"],
          ["綜合評分", "每晚重新計算的 0–100 分技術面／基本面綜合排名"],
          ["一次性提醒", "觸發一次後就會失效，但會保留在清單中作為紀錄，直到手動刪除"],
        ]} />
      </>
    ),
  },
  scanner: {
    title: "選股器",
    body: (
      <>
        <p>
          選股器依綜合評分篩選追蹤的股票池。藍紫色範本對應固定評分區間——動能股（75 分以上）、
          優質觀察（60–79 分）、中性（41–59 分）、偏弱／避開（40 分以下）。琥珀色範本則將當晚評分前 100 名依排名分級——
          前 10 名（第 1–10 名）、其後 20 名（11–30）、中間 40 名（31–70）、後 30 名（71–100）——即使沒有股票達到固定區間也會有結果。也可以用滑桿自訂區間。
          結果可排序，點擊股票代號即可開啟該股的詳細頁面。
        </p>
        <p>
          結果旁會顯示目前的市場狀態；在風險趨避的市場環境下，評分的解讀應該更為保守。
        </p>
        <Concepts items={[
          ["綜合評分", "每晚依技術面、動能與基本面重新計算的 0–100 分排名"],
          ["市場狀態", "大盤目前屬於多頭、空頭或盤整的分類"],
          ["掃描範本", "預先儲存的評分區間與條件，可一鍵套用掃描"],
        ]} />
      </>
    ),
  },
  trade: {
    title: "下單",
    body: (
      <>
        <p>
          手動下單會經過與自動化策略相同的風險關卡——部位大小、停損／停利、每一項風險檢查在這裡同樣適用。
          若委託遭拒，會列出未通過的檢查項目，而不是一個籠統的錯誤訊息。
          委託僅限做多的市價或限價單；輸入有效股票代號後，進場價、停損、
          停利與數量都會自動預填——數量沿用與自動化策略相同的每筆風險部位計算方式——欄位仍可編輯，但數量為必填。
        </p>
        <p>
          平倉與出場是分開的兩件事：如果是包裹單，停損或停利腳會在券商端自動成交；
          也可以在這裡對單一持倉直接以市價強制平倉（點兩次以確認），不會影響其他持倉。
        </p>
        <Concepts items={[
          ["包裹單", "同時附帶停損與停利腳的進場委託單"],
          ["固定比例部位計算", "依帳戶淨值與停損距離換算出的部位大小"],
          ["風險關卡", "下單前的檢查清單——部位大小、產業曝險、波動度等"],
        ]} />
      </>
    ),
  },
  portfolio: {
    title: "投資組合",
    body: (
      <>
        <p>
          目前持倉的全貌：券商端的部位與損益、資產配置、含斷路器狀態的風險快照，以及委託稽核紀錄。
          績效圖將你的權益與 SPY 都以區間起點為 100 做標準化，方便直接比較相對表現。
        </p>
        <p>
          壓力測試會用每個部位的 beta 值，重現歷史危機情境（2008 金融海嘯、COVID、2022 升息、網路泡沫）
          對目前持倉的衝擊。避險建議則會請 AI 依即時風險快照，估算保護性賣權、指數價差與波動率避險的規模。
        </p>
        <Concepts items={[
          ["標準化基期 100", "兩個數列都以第一個資料點為 100 做指數化，方便直接比較漲跌幅"],
          ["Beta", "對大盤變動的敏感度；beta 為 2.0 的部位，波動約為大盤衝擊的 2 倍"],
          ["斷路器", "因單日虧損或最大回撤超限而觸發的自動化暫停機制"],
          ["模擬模式", "委託會送往券商的模擬帳戶，不涉及真實資金"],
        ]} />
      </>
    ),
  },
  stock: {
    title: "個股詳情",
    body: (
      <>
        <p>
          單一股票的研究頁面：含成交量的日線 K 線圖、可選的 EMA 9/21 均線疊圖、近四季基本面數據、
          近期情緒指標，以及可隨選產生的 AI 交易計畫，內含進場區間、目標價、停損與主要風險。
        </p>
        <p>
          股票代號下方的即時買賣價由報價 websocket 更新。
          AI 交易計畫會快取一小時——若有重大新聞或大幅波動，可重新產生以取得最新分析。
        </p>
        <Concepts items={[
          ["EMA 9/21", "快、慢兩條指數移動平均線；黃金交叉／死亡交叉可用來判斷短線趨勢"],
          ["EPS 超預期幅度", "實際公布的每股盈餘超越市場共識預估的幅度"],
          ["情緒分數", "新聞／社群語氣的標準化分數，大於 0 偏正面，小於 0 偏負面"],
          ["風險報酬比", "建議交易計畫的報酬與風險比值（目標距離 ÷ 停損距離）"],
        ]} />
      </>
    ),
  },
  chat: {
    title: "AI 助理",
    body: (
      <>
        <p>
          具備對話能力的分析助理，伺服器會在每一輪對話中即時注入平台資料——目前市場狀態、你的持倉、
          選股器結果——因此像「NVDA 現在的交易計畫是什麼？」這類問題，回答依據的是即時資料，而非過時的訓練資料。
        </p>
        <p>
          對話紀錄保存在瀏覽器本機（最近 40 則訊息），每次請求會附上最近 20 輪對話。
          請將回覆視為研究輔助，而非投資建議。
        </p>
        <Concepts items={[
          ["情境注入", "伺服器在每個提示前附加即時市場／投資組合資料"],
          ["有限對話紀錄", "只傳送最近幾輪對話，讓回應更快、更聚焦"],
        ]} />
      </>
    ),
  },
  backtester: {
    title: "回測",
    body: (
      <>
        <p>
          在投入真實資金前，先用歷史資料測試策略：選擇策略、調整參數、選取股票與日期區間後執行回測。
          結果包含完整績效指標、權益與回撤曲線、逐筆交易紀錄，以及可選的蒙地卡羅重抽樣分析。
        </p>
        <p>
          核准檢查清單就是平台上線前的把關標準——策略必須通過每一項檢查，自動化才能實際執行。
          未通過的檢查項目會以紅色標示。
        </p>
        <Concepts items={[
          ["夏普比率／索提諾比率", "風險調整後報酬；索提諾比率只懲罰下檔波動"],
          ["最大回撤", "測試期間權益從高點到低點的最大跌幅"],
          ["Calmar 比率", "年化報酬率除以最大回撤——衡量每承受一分風險換得多少報酬"],
          ["蒙地卡羅模擬", "多次打亂交易順序，以估算可能結果的分佈範圍"],
          ["Alpha", "同期間超越 SPY 基準的超額報酬"],
          ["前推分析", "反覆進行樣本外測試，以避免策略過度配適"],
        ]} />
      </>
    ),
  },
  automation: {
    title: "自動化",
    body: (
      <>
        <p>
          自動化交易的控制中心。頂部橫幅顯示斷路器狀態：當單日虧損或回撤超過限制時，自動化會自動暫停，
          也可以在此手動暫停或恢復。風險限制在介面上為唯讀，僅能透過伺服器端設定調整。
        </p>
        <p>
          「自動化何時會下單？」面板是進出場條件的權威說明——完整的自動買進條件
          （啟用開關、模擬模式、AI 交易計畫的分數／信心度、全部 13 項風險檢查）
          與自動賣出觸發條件（包裹單的停利／停損腳，加上單日虧損與回撤斷路器，這兩者會強制平倉所有部位）
          都列在其中。除此之外沒有其他自動賣出訊號——所有出場都屬於這四種之一。
          該面板標題的「自動買進」按鈕，與「設定」頁面中的預設開關
          是同一個開關，即時生效、無需重啟——但每日 AI 交易計畫排程仍然只會在模擬模式下執行，不受此設定影響。
        </p>
        <p>
          手動強制平倉會以市價關閉所有未平倉部位並暫停自動化，需輸入確認字句才能執行。
          委託表格依策略分組顯示稽核紀錄，每列的「來源」欄位會標示該筆委託是由自動化還是真人下的。
        </p>
        <Concepts items={[
          ["斷路器", "因單日虧損或最大回撤超限而自動暫停（並強制平倉）的機制"],
          ["包裹單", "進場委託同時附帶停利與停損腳，一併送出"],
          ["綜合評分", "每晚更新的技術面／基本面評分；僅 75 分以上才會產生 AI 交易計畫"],
          ["稽核紀錄", "平台送出的每一筆委託，含成交與狀態"],
          ["模擬／實盤", "每筆委託是模擬還是真實資金執行"],
          ["可用資金", "可用於新部位的資金，包含券商提供的融資額度"],
        ]} />
      </>
    ),
  },
  journal: {
    title: "交易日誌",
    body: (
      <>
        <p>
          已平倉的完整交易會從委託稽核紀錄自動寫入日誌（賣單成交後幾分鐘內、每晚，或手動點擊「立即同步」）。
          統計列摘要你的交易優勢：勝率、獲利因子與每筆交易期望值。可依策略、股票代號、市場狀態等維度切分損益，
          找出報酬真正的來源。
        </p>
        <p>
          優勢報告會標出統計上偏離你基準表現的群組——找出真正的優勢與真正的破口。
          防範沖銷偵測列出 30 天內虧損後又買回的區間，並可匯出僅供估算、不可用於報稅的 Form 8949 CSV。
          逐筆 AI 交易檢討與每週摘要，能把原始紀錄轉化為可供覆盤的筆記。
        </p>
        <Concepts items={[
          ["獲利因子", "總獲利 ÷ 總虧損；高於 1.5 通常算健康"],
          ["期望值", "每筆交易的平均損益——用金額表示你的交易優勢"],
          ["防範沖銷規則", "同一股票在 30 天內虧損賣出又買回，該筆虧損將不得認列為稅務虧損"],
          ["交易檢討", "AI 針對單筆已平倉交易，依完整情境所做的覆盤分析"],
        ]} />
      </>
    ),
  },
  noobMode: {
    title: "新手模式",
    body: (
      <>
        <p>
          完全免動手的自動化方式：套用平台既有的夜間 AI 交易計畫產生流程，只是套用在你另外設定的一小筆金額上
          ——並非另一套獨立策略。在本頁設定金額、風險等級與持有期間後開啟開關，背景工作會依你選擇的
          期間自動進場並強制平倉。
        </p>
        <p>
          「當沖」持有期間會在開盤時進場，依據前一晚的 AI 分析，並非即時盤中掃描。每個風險等級也各自帶有
          單日虧損「冷卻機制」——與「自動化」頁面上涵蓋整個帳戶的斷路器是分開的（兩者會疊加）——
          當你設定金額的虧損超過該等級門檻時，新手模式會暫停至當天結束。此功能僅會在模擬交易模式下運作。
        </p>
        <Concepts items={[
          ["風險等級", "保守／平衡／積極——決定部位大小與單日虧損冷卻機制的門檻（-2%／-3%／-5%）"],
          ["持有期間", "當沖／週交易／月交易——新手模式部位在被強制平倉前的持有時間"],
          ["冷卻機制", "虧損超過門檻後，當天暫停新手模式的機制，與涵蓋整個帳戶的斷路器分開"],
        ]} />
      </>
    ),
  },
};

export type GuideId = keyof typeof GUIDES_EN;

/** Whole-entry fallback: a guide missing from `zh` renders fully in English
 * rather than mixing a translated title with an untranslated body. */
export function pickGuide<T>(
  id: string,
  lang: Language,
  en: Record<string, T>,
  zh: Record<string, T>,
): T {
  return lang === "zh-TW" ? (zh[id] ?? en[id]) : en[id];
}

export function useGuide(id: GuideId): GuideContent {
  const language = useUi((s) => s.language);
  return pickGuide(id, language, GUIDES_EN, GUIDES_ZH_TW);
}
