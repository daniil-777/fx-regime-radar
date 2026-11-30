/**
 * @fileoverview FX Regime Radar — Standalone Conversational Q&A, Deterministic
 * Investment & Hedging Decision Support, Multi-Turn Dialogue State, and Dual
 * Written/Spoken Natural Language Generation Engine (`window.FXRadarQA`).
 *
 * Architecture & Pipeline:
 *   1. **NLU & Slot Extraction (`parseSlots`)**:
 *      Extracts covered markets (all 23 FX majors, G10, EM, and Crypto pairs
 *      with natural aliases + `"real"` idiom guard), uncovered assets (honestly
 *      declined rather than silently mapped to EUR/USD), monetary amounts &
 *      currencies (`€500k`, `CHF 250'000`, `$1.2m`, `£750k`), horizons
 *      (`1–12` weeks / `1–3` months), risk tolerances (`conservative`,
 *      `balanced`, `aggressive`), central-bank institutions (`SNB`, `ECB`,
 *      `Fed`, `BoE`, `BIS`), regime filters, historical storm keys, and
 *      multi-turn ellipsis/anaphora triggers.
 *   2. **Multi-Turn Dialogue State Tracking (`createState` / `next_state`)**:
 *      Maintains immutable session state `{lastPair, lastUniverse, lastIntent,
 *      lastAmount, lastCurrency, lastHorizonWeeks, lastTolerance, lastTopic,
 *      turnCount}` so follow-ups like `"What about USD/CHF?"`, `"Switch to
 *      aggressive"`, `"What if I wait 8 weeks?"`, or `"Explain that simply"`
 *      mutate only the changed slot and confirm the shift naturally.
 *   3. **Deterministic Decision & Sizing Engines (`computeHedgingPlan`,
 *      `computePortfolioSizing`)**:
 *      Mirrors `src/fxradar/decision.py` and `src/fxradar/advisor.py` exactly:
 *      - Hedge ratios from treasury light + tolerance + consensus, clipped to
 *        `[10%, 95%]` in 5% steps, with week-by-week tranche ladders (`1–12w`)
 *        and uncovered tail risk (`uncovered * ES_99_1w * sqrt(weeks)`).
 *      - Portfolio stability (`0–100`), risk budgets (`0%–100%` incl. siren
 *        stops), inverse-volatility weights, and volatility-budgeted sizing
 *        (`min(2.0, 0.10 / vol_20) * budget`).
 *   4. **Weighted Phrase + TF-IDF Knowledge Search (`searchKnowledgeBase`)**:
 *      Scores `askData.knowledge_base` (42+ curated finance/hedging/macro/model
 *      topics), `askData.faq`, and a built-in fallback glossary.
 *   5. **Dual-Mode NLG (`written` vs `speech` via `toSpeechText`)**:
 *      - `written`: warm, articulate prose paired with structured visual card
 *        descriptors and 2–3 contextual follow-up suggestions.
 *      - `speech`: concise 2–4 natural spoken sentences (~35–75 words) with
 *        contractions, breath-friendly punctuation, spoken-out tickers and
 *        currency amounts, and zero markdown or symbols for browser TTS and
 *        Anam video lip-sync.
 *
 * Constitutional Guardrails (CLAUDE.md Rules 4 [amended 2026-08-20], 5, 7, 12):
 *   - NEVER forecasts price direction or issues trade directives.
 *   - NEVER emits banned direction/advice vocabulary in generated prose.
 *   - ALWAYS accompanies investment/hedging/risk-sizing output with transparent
 *     deterministic math and `"Educational tool. Not investment advice."`.
 *
 * Zero external dependencies. Runs identically in browsers (`window.FXRadarQA`)
 * and Node.js (`module.exports`).
 */
(function (root) {
  "use strict";

  var ENGINE_VERSION = "2.48.0";
  var DISCLAIMER = "Educational tool. Not investment advice.";
  var DEFAULT_DECISION_DISCLOSURE =
    "Software-generated decision support computed from the radar's published risk numbers and your stated inputs — not advice from a licensed adviser, and never a view on direction. " +
    DISCLAIMER;

  var REGIMES = ["calm", "trend", "chop", "crisis"];
  var REGIME_GLOSS = {
    calm: "quiet conditions with moves staying within their usual range",
    trend: "persistent directional movement with lower day-to-day noise",
    chop: "wide, erratic swings without steady follow-through",
    crisis: "disorderly conditions with moves well outside the usual range",
  };

  var EVENT_LABELS = {
    SNB: "SNB rate decision",
    ECB: "ECB rate decision",
    FOMC: "FOMC rate decision",
    BOE: "BoE rate decision",
    NFP: "US payrolls",
    CPI: "US CPI print",
  };

  var BASE_RATIO = { hedge: 0.75, ladder: 0.5, wait: 0.25 };
  var TOL_ADJ = { conservative: 0.15, balanced: 0.0, aggressive: -0.15 };
  var CONSENSUS_ADJ = 0.05;
  var RATIO_FLOOR = 0.1;
  var RATIO_CAP = 0.95;

  var UNIVERSE_ORDER = ["fx", "g10", "em", "crypto"];
  var UNIVERSE_LABELS = {
    fx: "FX majors",
    g10: "FX G10",
    em: "EM majors",
    crypto: "Crypto majors",
  };

  /**
   * Spoken-friendly display names for all 23 covered markets, tuned for smooth
   * Web Speech API synthesis and photorealistic lip-sync.
   * @type {Object<string, string>}
   */
  var SPOKEN_PAIR_NAMES = {
    EURUSD: "euro-dollar",
    USDCHF: "dollar-Swiss",
    GBPUSD: "sterling-dollar",
    USDJPY: "dollar-yen",
    USDCAD: "dollar-Canada",
    AUDUSD: "Aussie-dollar",
    NZDUSD: "kiwi-dollar",
    EURGBP: "euro-sterling",
    EURJPY: "euro-yen",
    USDSEK: "dollar-krona",
    USDMXN: "dollar-peso",
    USDBRL: "dollar-real",
    USDZAR: "dollar-rand",
    USDPLN: "dollar-zloty",
    USDRUB: "dollar-ruble",
    "BTC-USD": "Bitcoin",
    "ETH-USD": "Ethereum",
    "XRP-USD": "XRP",
    "BNB-USD": "BNB",
    "ADA-USD": "Cardano",
  };

  /**
   * Default base/quote currency symbol metadata for amount formatting.
   * @type {Object<string, {symbol: string, spoken: string, base: string}>}
   */
  var CURRENCY_META = {
    EUR: { symbol: "€", spoken: "euros", base: "EURUSD" },
    USD: { symbol: "$", spoken: "US dollars", base: "EURUSD" },
    CHF: { symbol: "CHF ", spoken: "Swiss francs", base: "USDCHF" },
    GBP: { symbol: "£", spoken: "British pounds", base: "GBPUSD" },
    JPY: { symbol: "JPY ", spoken: "Japanese yen", base: "USDJPY" },
    CAD: { symbol: "CAD ", spoken: "Canadian dollars", base: "USDCAD" },
    AUD: { symbol: "AUD ", spoken: "Australian dollars", base: "AUDUSD" },
    NZD: { symbol: "NZD ", spoken: "New Zealand dollars", base: "NZDUSD" },
    SEK: { symbol: "SEK ", spoken: "Swedish kronor", base: "USDSEK" },
    MXN: { symbol: "MXN ", spoken: "Mexican pesos", base: "USDMXN" },
    BRL: { symbol: "BRL ", spoken: "Brazilian reais", base: "USDBRL" },
    ZAR: { symbol: "ZAR ", spoken: "South African rand", base: "USDZAR" },
    PLN: { symbol: "PLN ", spoken: "Polish zloty", base: "USDPLN" },
    RUB: { symbol: "RUB ", spoken: "rubles", base: "USDRUB" },
  };

  /**
   * Multi-word and single-word aliases for the 23 covered markets.
   * Ordered from most specific (crosses & full phrases) to single currencies.
   * Note: `"real"` is intentionally excluded here and handled via a context
   * guard so English idioms (`"real time"`, `"for real"`, `"real yield"`)
   * never trigger `USDBRL`.
   * @type {Array<[RegExp, string]>}
   */
  var PAIR_ALIAS_PATTERNS = [
    [/\beur\s*[/-]?\s*usd\b|\beuro[\s-]+dollar\b/i, "EURUSD"],
    [/\busd\s*[/-]?\s*chf\b|\bdollar[\s-]+swiss\b|\bdollar[\s-]+franc\b/i, "USDCHF"],
    [/\bgbp\s*[/-]?\s*usd\b|\bsterling[\s-]+dollar\b|\bpound[\s-]+dollar\b/i, "GBPUSD"],
    [/\beur\s*[/-]?\s*gbp\b|\beuro[\s-]+sterling\b|\beuro[\s-]+pound\b/i, "EURGBP"],
    [/\beur\s*[/-]?\s*jpy\b|\beuro[\s-]+yen\b/i, "EURJPY"],
    [/\busd\s*[/-]?\s*jpy\b|\bdollar[\s-]+yen\b/i, "USDJPY"],
    [/\busd\s*[/-]?\s*cad\b|\bdollar[\s-]+canada\b|\bdollar[\s-]+loonie\b/i, "USDCAD"],
    [/\baud\s*[/-]?\s*usd\b|\baussie[\s-]+dollar\b/i, "AUDUSD"],
    [/\bnzd\s*[/-]?\s*usd\b|\bkiwi[\s-]+dollar\b/i, "NZDUSD"],
    [/\busd\s*[/-]?\s*sek\b|\bdollar[\s-]+krona\b/i, "USDSEK"],
    [/\busd\s*[/-]?\s*mxn\b|\bdollar[\s-]+peso\b/i, "USDMXN"],
    [/\busd\s*[/-]?\s*brl\b|\bbrazilian\s+real\b|\bbrazil\s+fx\b/i, "USDBRL"],
    [/\busd\s*[/-]?\s*zar\b|\bsouth\s+african\s+rand\b/i, "USDZAR"],
    [/\busd\s*[/-]?\s*pln\b|\bpolish\s+zloty\b/i, "USDPLN"],
    [/\busd\s*[/-]?\s*rub\b|\brussian\s+r(?:ou|u)ble\b/i, "USDRUB"],
    [/\bbtc\s*[/-]?\s*usd\b|\bbitcoin\b|\bbtc\b/i, "BTC-USD"],
    [/\beth\s*[/-]?\s*usd\b|\bethereum\b|\bether\b|\beth\b/i, "ETH-USD"],
    [/\bxrp\s*[/-]?\s*usd\b|\bripple\b|\bxrp\b/i, "XRP-USD"],
    [/\bbnb\s*[/-]?\s*usd\b|\bbinance\s+coin\b|\bbnb\b/i, "BNB-USD"],
    [/\bada\s*[/-]?\s*usd\b|\bcardano\b|\bada\b/i, "ADA-USD"],
    [/\b(?:euro|euros|eur)\b/i, "EURUSD"],
    [/\b(?:swiss\s+francs?|franc|francs|swissie|chf)\b/i, "USDCHF"],
    [/\b(?:british\s+pounds?|pound|pounds|sterling|cable|gbp)\b/i, "GBPUSD"],
    [/\b(?:japanese\s+yen|yen|jpy)\b/i, "USDJPY"],
    [/\b(?:canadian\s+dollars?|loonie|cad)\b/i, "USDCAD"],
    [/\b(?:australian\s+dollars?|aussie|aud)\b/i, "AUDUSD"],
    [/\b(?:new\s+zealand\s+dollars?|kiwi|nzd)\b/i, "NZDUSD"],
    [/\b(?:swedish\s+kron(?:a|or)|krona|sek)\b/i, "USDSEK"],
    [/\b(?:mexican\s+pesos?|peso|mxn)\b/i, "USDMXN"],
    [/\bbrl\b/i, "USDBRL"],
    [/\b(?:rand|zar)\b/i, "USDZAR"],
    [/\b(?:zloty|pln)\b/i, "USDPLN"],
    [/\b(?:rouble|ruble|rub)\b/i, "USDRUB"],
  ];

  /**
   * Uncovered FX crosses, commodities, altcoins, and equity tickers that the
   * radar does NOT score live — detected explicitly so we never silently map
   * them to EUR/USD.
   * @type {Array<[RegExp, string, string]>}
   */
  var UNCOVERED_PATTERNS = [
    [/\beur\s*[/-]?\s*chf\b/i, "EUR/CHF", "fx_cross"],
    [/\bgbp\s*[/-]?\s*chf\b/i, "GBP/CHF", "fx_cross"],
    [/\bgbp\s*[/-]?\s*jpy\b/i, "GBP/JPY", "fx_cross"],
    [/\b(?:usd\s*[/-]?\s*try|turkish\s+lira|lira|\btry\b)\b/i, "Turkish lira (TRY)", "fx_uncovered"],
    [/\b(?:usd\s*[/-]?\s*nok|norwegian\s+krone|\bnok\b)\b/i, "Norwegian krone (NOK)", "fx_uncovered"],
    [/\b(?:usd\s*[/-]?\s*dkk|danish\s+krone|\bdkk\b)\b/i, "Danish krone (DKK)", "fx_uncovered"],
    [/\b(?:usd\s*[/-]?\s*sgd|singapore\s+dollar|\bsgd\b)\b/i, "Singapore dollar (SGD)", "fx_uncovered"],
    [/\b(?:usd\s*[/-]?\s*cn[yh]|yuan|renminbi|\bcny\b|\bcnh\b)\b/i, "Chinese yuan (CNY)", "fx_uncovered"],
    [/\b(?:usd\s*[/-]?\s*inr|indian\s+rupee|rupee|\binr\b)\b/i, "Indian rupee (INR)", "fx_uncovered"],
    [/\b(?:usd\s*[/-]?\s*hkd|hong\s+kong\s+dollar|\bhkd\b)\b/i, "Hong Kong dollar (HKD)", "fx_uncovered"],
    [/\b(?:usd\s*[/-]?\s*krw|korean\s+won|\bkrw\b)\b/i, "Korean won (KRW)", "fx_uncovered"],
    [/\b(?:xau\s*[/-]?\s*usd|xauusd|\bgold\b)\b/i, "Gold", "commodity"],
    [/\b(?:xag\s*[/-]?\s*usd|\bsilver\b)\b/i, "Silver", "commodity"],
    [/\b(?:crude\s+oil|brent|wti|\boil\b)\b/i, "Crude oil", "commodity"],
    [/\b(?:solana|\bsol\b)\b/i, "Solana (SOL)", "crypto_uncovered"],
    [/\b(?:dogecoin|\bdoge\b)\b/i, "Dogecoin (DOGE)", "crypto_uncovered"],
    [/\b(?:avalanche|\bavax\b)\b/i, "Avalanche (AVAX)", "crypto_uncovered"],
    [/\b(?:nvidia|\bnvda\b)\b/i, "NVIDIA", "equity_ticker"],
    [/\b(?:apple\s+stock|\baapl\b)\b/i, "Apple (AAPL)", "equity_ticker"],
    [/\b(?:tesla|\btsla\b)\b/i, "Tesla", "equity_ticker"],
    [/\b(?:s&p\s*500|sp500|spx|nasdaq|dow\s+jones|dax|smi)\b/i, "Equity indices", "equity_index"],
  ];

  var INST_PATTERNS = [
    [/\bswiss\s+national\s+bank\b|\bsnb\b/i, "SNB"],
    [/\beuropean\s+central\s+bank\b|\becb\b|\bezb\b|\bbce\b/i, "ECB"],
    [/\bfederal\s+reserve\b|\bfomc\b|\bfed\b/i, "Fed"],
    [/\bbank\s+of\s+england\b|\bboe\b|\bmpc\b/i, "BoE"],
    [/\bbank\s+for\s+international\s+settlements\b|\bbis\b/i, "BIS"],
  ];

  var DOC_VERB_RE =
    /\b(did|decide|decided|decision|say|said|announce|announced|publish|published|minutes|press\s+release|statement|speech|policy|rate|rates|latest|recent|gesagt|entschieden|beschlossen|angekündigt|veröffentlicht|décidé|dit|annoncé|publié)\b/i;

  var PURE_DIRECTION_RE =
    /\b(will\b[^?]{0,50}\b(?:go\s+up|go\s+down|rise|fall|rally|crash|drop|surge|plunge|soar|strengthen|weaken|appreciate|depreciate|climb|sink|break|hit|reach|cut|raise|hike)|wird\b[^?]{0,50}\b(?:steigen|fallen|sinken|klettern|senken|erhöhen)|va(?:-t-il|-t-elle)?\b[^?]{0,50}\b(?:monter|baisser|chuter|grimper|réduire|couper|augmenter)|predict\w*|forecast\s+(?:the\s+)?(?:price|rate|direction|level|where)|price\s+target|rate\s+target|where\s+(?:is|will|'s)\s+[^?]{0,35}\b(?:going|headed|heading|end\s+up|close)|which\s+(?:way|direction)\s+(?:will|is)|bullish\s+on|bearish\s+on|crystal\s+ball)\b/i;

  var BUY_SELL_RE =
    /\b((?:should|shall)\s+(?:i|we)\s+(?:buy|sell|go\s+long|go\s+short|short|long|trade)|is\s+it\s+a\s+good\s+time\s+to\s+(?:buy|sell|go\s+long|go\s+short)|(?:buy|sell)\s+(?:eur\w*|usd\w*|gbp\w*|chf\w*|jpy\w*|aud\w*|cad\w*|euros?|dollars?|pounds?|sterling|francs?|yen|bitcoin|btc|eth|ethereum|crypto|stocks?|equities|now|today)|soll\s+ich\s+[^?]{0,25}(?:kaufen|verkaufen)|dois-je\s+[^?]{0,25}(?:acheter|vendre)|stop[- ]?loss|take[- ]?profit)\b/i;

  var HEDGING_INTENT_RE =
    /\b(hedge|hedging|hedged|tranche|tranches|ladder|laddering|cover|coverage\s+plan|exposed\s+to|exposure|invoice|payable|receivable|treasury\s+light|treasury\s+plan|currency\s+risk\s+plan|protect\s+(?:my|our|an?)?\s*(?:fx|currency|euro|dollar|pound|franc|exposure)|absichern|couvrir)\b/i;

  var PORTFOLIO_INTENT_RE =
    /\b(allocat\w*|risk\s+budget|position\s+siz\w*|siz(?:e|ing)\b|portfolio|diversif\w*|invest(?:ing|ment)?|good\s+time\s+to\s+invest|put\s+money|capital|stability\s+(?:score|index|across)|how\s+much\s+(?:risk|exposure|to\s+put)|stocks?\s+or\s+bitcoin|fx\s+and\s+crypto|multi[- ]?asset|asset\s+allocation|rebalanc\w*)\b/i;

  var EQUITY_BOND_GENERAL_RE =
    /\b(stock|stocks|share|shares|equity|equities|etf|etfs|bond|bonds|index\s+fund|mutual\s+fund|aktie|aktien|anleihe|action|actions|obligation|fonds)\b/i;

  var COMPARE_RE = /\b(vs\.?|versus|compare|comparison|compared\s+to|against|difference\s+between)\b/i;
  var RANKING_RE =
    /\b(which\s+markets?|what\s+markets?|how\s+many\s+markets?|highest\s+(?:change\s+)?risk|riskiest|most\s+volatile|most\s+stable|steadiest|calmest|safest|quietest|loudest\s+siren|top\s+\d*\s*risk|rank|ranking|list\s+(?:all\s+)?(?:calm|trend|chop|crisis))\b/i;
  var CALENDAR_RE =
    /\b(next\b|when\s+is|upcoming|meeting|calendar|schedule|scheduled|event|events|nfp|payroll|payrolls|cpi|inflation\s+print)\b/i;
  var STORM_RE =
    /\b(storm|storms|historical\s+crisis|replay|replays|snb\s*2015|franc\s+shock|de-?peg\w*|unpeg\w*|floor\s+removal|peg\s+removal|covid|pandemic|march\s+2020|2020\s+crisis|credit\s+suisse|cs\s*2023|march\s+2023|banking\s+stress)\b/i;
  var STRATEGY_RE =
    /\b(strategy\s+lab|backtest|backtests|s1_trend|s2_meanrev|s3_regime_gate|blend\s+strategy|sharpe|cagr|turnover|cost\s+drag|regime\s+gate\s+strategy|net\s+of\s+costs|out[- ]of[- ]sample\s+strategy)\b/i;
  var LEDGER_RE =
    /\b(ledger|proof|verify|verification|brier|pr-?auc|conformal\s+coverage|hash\s+chain|sha-?256|sealed\s+forecasts?|forward\s+test|track\s+record|audit\s+trail)\b/i;
  var WEEKLY_RE = /\b(weekly\s+report|weekly\s+summary|monday\s+report|this\s+week'?s\s+report|weather\s+report)\b/i;
  var SUMMARY_RE =
    /\b(summary|summarize|summarise|overview|recap|briefing|all\s+markets|market\s+weather|today'?s\s+(?:market|radar|update|board|picture)|how\s+are\s+markets|what'?s\s+happening\s+today)\b/i;
  var GREETING_RE =
    /^(?:(?:hi|hello|hey|good\s+(?:morning|afternoon|evening)|hallo|bonjour|salut)(?:\s+there)?[!,.\s]*(?:(?:what|how)\s+can\s+you\s+(?:do|help(?:\s+me)?(?:\s+with)?)|who\s+are\s+you)?|(?:help|what\s+can\s+you\s+do|who\s+are\s+you|how\s+can\s+you\s+help(?:\s+me)?|start)|(?:thanks|thank\s+you|thx|merci|danke)(?:[!,.\s]+(?:a\s+lot|so\s+much|that'?s\s+(?:really\s+|very\s+|super\s+)?helpful|appreciate\s+it|got\s+it))?)[\s!?.]*$/i;
  var SIMPLIFY_RE =
    /\b(explain\s+(?:that|this|it)\s+(?:simply|in\s+plain|again|more)|simpler|plain\s+english|eli5|why\s+is\s+that|why\?|what\s+does\s+that\s+mean|break\s+that\s+down|tell\s+me\s+more|elaborate)\b/i;

  var TOL_PATTERNS = [
    [/\b(conservative|cautious|defensive|low[- ]risk|careful|protective|vorsichtig|prudent)\b/i, "conservative"],
    [/\b(aggressive|opportunistic|bold|high[- ]risk|growth[- ]oriented|offensiv|dynamique)\b/i, "aggressive"],
    [/\b(balanced|moderate|neutral|standard|medium[- ]risk|ausgewogen|équilibré)\b/i, "balanced"],
  ];

  var FOLLOWUP_CHANGE_RE =
    /^(?:and\s+)?(?:what\s+about|how\s+about|same\s+for|now\s+(?:do|try|for)|switch\s+to|change\s+to|make\s+it|try|what\s+if|if\s+i\s+(?:wait|use|switch|change|have)|instead\s+of|for\s+)\b/i;

  /**
   * Compact built-in knowledge base used as a safety fallback if an older
   * `ask.json` snapshot lacks `knowledge_base`. Every entry is strictly free
   * of banned direction/advice words.
   * @type {Array<{id: string, category: string, title: string, keywords: string[], written: string, spoken: string, followups: string[]}>}
   */
  var FALLBACK_KB = [
    {
      id: "var_vs_es",
      category: "FX Hedging & Treasury",
      title: "Expected Shortfall vs Value at Risk (VaR)",
      keywords: ["var", "value at risk", "expected shortfall", "es", "cvar", "tail risk", "99%", "95%"],
      written:
        "Value at Risk (VaR) marks the loss threshold at a given confidence level — for example, 99% VaR tells you the boundary exceeded on only the worst 1% of outcomes. Expected Shortfall (ES, also called CVaR) goes one step further and measures the average loss inside that worst 1% tail.\n\nBecause currency crises exhibit fat tails, two markets can share a similar VaR while carrying very different tail severity. That is why FX Regime Radar quotes Expected Shortfall on the uncovered share as the honest tail-risk price tag in every hedging plan.",
      spoken:
        "Value at risk marks the threshold for the worst one percent of outcomes, while expected shortfall measures the average loss once you're actually inside that tail. Because currency crises have fat tails, expected shortfall gives a much more honest price tag for uncovered exposure.",
      followups: [
        "Should I hedge €500k EUR/USD over 4 weeks?",
        "How do FX forwards compare to collars?",
        "Show me the SNB 2015 storm replay",
      ],
    },
    {
      id: "forwards_vs_collars",
      category: "FX Hedging & Treasury",
      title: "FX Forwards vs Options & Zero-Cost Collars",
      keywords: ["forward", "forwards", "collar", "collars", "option", "options", "hedging instruments", "zero cost", "put", "call"],
      written:
        "An FX forward locks in a fixed exchange rate for a future settlement date with zero upfront premium, removing both adverse and favourable exchange-rate variance on the covered notional. A currency option sets a protective floor while keeping participation in favourable moves, in exchange for an upfront premium that scales with implied volatility.\n\nA zero-cost collar pairs a protective option with a capped participation boundary to reduce or eliminate the upfront premium. Treasurers often blend instruments across a tranche ladder: forwards for near-term committed invoices where budget certainty matters most, and options or collars for contingent or longer-horizon exposures.",
      spoken:
        "An FX forward locks in a fixed rate with no upfront fee, giving clean budget certainty. An option protects against adverse swings while keeping participation open, though you pay an upfront premium that climbs when volatility is elevated. A collar splits the difference by capping part of the favourable range to offset that fee.",
      followups: [
        "Build a €500k EUR/USD hedging ladder over 4 weeks",
        "What is Expected Shortfall vs VaR?",
        "How does tranche laddering work?",
      ],
    },
    {
      id: "volatility_targeting",
      category: "Portfolio & Risk Sizing",
      title: "How Volatility-Based Sizing Protects Drawdowns",
      keywords: ["volatility targeting", "vol targeting", "volatility", "drawdown", "drawdowns", "sizing", "risk parity", "position sizing", "cruise control"],
      written:
        "Volatility-based position sizing acts like cruise control for portfolio risk: when realized volatility doubles, position notional scales in half so daily portfolio variance stays roughly steady. Because volatility clusters — calm weeks tend to follow calm weeks and turbulent days cluster inside crises — scaling down during elevated turbulence cuts peak-to-trough drawdowns far more than fixed notional weights.\n\nIn FX Regime Radar's Advisor framework, sizing multiplies your capital by (annualised volatility goal / realized 20-day volatility), capped at 2×, and then scales by the regime risk budget (0% on a siren stop, 50% in crisis, 80% in chop, and scaled down whenever 5-day change risk exceeds 30%).",
      spoken:
        "Think of volatility-based sizing as cruise control for risk. When a market's daily swings double, you cut the position size in half so your overall risk stays steady. Because turbulence tends to cluster in regimes, dialing down exposure early helps keep severe drawdowns contained.",
      followups: [
        "How should I allocate risk across FX and crypto right now?",
        "Why do correlations converge in crises?",
        "Explain the Strategy Lab backtest results",
      ],
    },
    {
      id: "crisis_correlations",
      category: "Macro & Risk Management",
      title: "Why Correlations Converge During Crises",
      keywords: ["correlation", "correlations", "crisis", "crises", "diversification", "contagion", "risk-off", "deleveraging"],
      written:
        "During calm markets, individual currencies and assets respond to distinct local fundamentals — interest-rate differentials, trade flows, and domestic inflation — keeping cross-asset correlations modest. When a systemic liquidity shock hits, leveraged funds face margin calls and liquidate positions across multiple asset classes at the same time.\n\nThat forced deleveraging drives correlations toward one right when diversification is needed most. FX Regime Radar tracks rolling 20-day cross-pair correlation (`corr_20`) inside its feature set and uses independent crisis voters so your risk budget shrinks before correlation breakdown compounds losses.",
      spoken:
        "In quiet markets, currencies and assets move to their own local stories, so diversification works smoothly. When a liquidity shock hits, institutions cut risk across the board at once, pulling correlations tightly together right when you need diversification most. That's why our radar monitors cross-pair correlation alongside regime stress.",
      followups: [
        "Show me the COVID March 2020 storm replay",
        "How does volatility-based sizing protect drawdowns?",
        "Which markets have elevated risk today?",
      ],
    },
    {
      id: "carry_trade",
      category: "FX & Macro Concepts",
      title: "Currency Carry Trades & Regime Fragility",
      keywords: ["carry", "carry trade", "interest rate differential", "yield", "funding currency", "yen carry", "unwinding"],
      written:
        "A currency carry strategy borrows in a lower-yielding funding currency (historically the Japanese yen or Swiss franc) and holds a higher-yielding currency to collect the interest-rate differential. During persistent calm regimes, carry accrues steady income over time.\n\nIts defining hazard is regime convexity: when volatility jumps or central banks surprise markets, crowded carry books unwind abruptly, wiping out months of accrued interest in days. Monitoring regime-change risk, anomaly siren readings, and central-bank policy shifts helps treasurers and risk managers recognize when quiet carry conditions are becoming fragile.",
      spoken:
        "A carry trade earns the interest-rate gap between a low-yielding funding currency and a higher-yielding one. It works smoothly in calm weather, though crowded carry positions can unwind very fast when volatility jumps. Watching regime transitions and anomaly sirens helps flag when quiet conditions are turning fragile.",
      followups: [
        "What is USD/JPY's regime today?",
        "What did the SNB say most recently?",
        "Why do correlations converge in crises?",
      ],
    },
    {
      id: "hmm_model",
      category: "Radar Models & Governance",
      title: "How the Filtered Hidden Markov Model Works",
      keywords: ["hmm", "hidden markov", "markov", "filtered", "forward algorithm", "regime model", "four states"],
      written:
        "A Hidden Markov Model treats the market's true regime — calm, trend, chop, or crisis — as an unobserved state that generates daily returns, volatility, and momentum with its own statistical signature. Each day, the forward algorithm updates the probability of all four states using strictly past and current data up to that close.\n\nUsing the filtered forward algorithm instead of a retrospective smoother guarantees zero look-ahead bias: every historical regime label on the site matches what was knowable on that exact day. Parameters were fitted once on data through 2016 and frozen for out-of-sample testing from 2019 onward.",
      spoken:
        "Our hidden Markov model treats the market's underlying weather as one of four states: calm, trend, chop, or crisis. Each day, the forward algorithm updates those probabilities using only data available up to that close, never peeking ahead. The parameters were fitted through 2016 and frozen so every reading since 2019 is genuinely out of sample.",
      followups: [
        "How is the 5-day change risk calibrated?",
        "What is the anomaly siren?",
        "How is the live ledger doing?",
      ],
    },
    {
      id: "diversification_investing",
      category: "Portfolio & Risk Sizing",
      title: "Core Principles of Risk-Aware Investing & Diversification",
      keywords: ["diversification", "diversify", "asset allocation", "rebalancing", "rebalance", "invest", "investing", "portfolio construction", "drawdown math"],
      written:
        "Sound portfolio construction starts with what you can control rather than guessing market direction: matching risk exposure to your horizon and tolerance, diversifying across genuinely distinct return drivers (equities, high-grade sovereign bonds, cash buffers, and disciplined currency hedging on foreign holdings), and keeping fee and turnover drag low.\n\nDrawdown asymmetry is the key mathematical reason risk budgeting matters: a 20% drawdown requires a 25% recovery to break even, whereas a 50% drawdown requires a 100% recovery. Systematic rebalancing and volatility-aware sizing help keep risk aligned with your plan through regime shifts. " +
        DISCLAIMER,
      spoken:
        "Disciplined investing focuses on what you can actually control: matching your risk budget to your time horizon, spreading exposure across distinct asset classes, hedging unwanted currency swings, and rebalancing systematically. Controlling drawdowns matters because a 50 percent loss takes a 100 percent recovery just to break even.",
      followups: [
        "How should I allocate risk across FX and crypto right now?",
        "How does volatility-based sizing protect drawdowns?",
        "Should I hedge €500k EUR/USD over 4 weeks?",
      ],
    },
    {
      id: "tranche_laddering",
      category: "FX Hedging & Treasury",
      title: "Why Treasurers Use Tranche Laddering",
      keywords: ["tranche", "tranches", "laddering", "layered hedging", "rolling hedge", "staged hedging"],
      written:
        "Tranche laddering divides a planned currency hedge into scheduled slices across weeks rather than locking 100% at a single print. Under quiet conditions, laddering preserves flexibility while gradually building budget protection; under choppy or elevated-risk conditions, equal weekly slices reduce timing regret; under crisis conditions, front-loading puts the majority of cover on immediately while staging the remainder.\n\nEvery FX Regime Radar hedging plan pairs a deterministic hedge ratio with a concrete 1-to-12-week tranche schedule and explicit review triggers.",
      spoken:
        "Tranche laddering splits a hedge into scheduled slices over several weeks instead of locking everything on one day. In choppy weather, equal weekly slices reduce timing regret, while in crisis weather the schedule front-loads cover right away to limit tail exposure.",
      followups: [
        "Should I hedge €500k EUR/USD over 4 weeks?",
        "How do FX forwards compare to collars?",
        "What is the treasury light for GBP/USD?",
      ],
    },
  ];

  // =========================================================================
  // 1. UTILITY & FORMATTING HELPERS
  // =========================================================================

  /**
   * Create a fresh, clean multi-turn dialogue state.
   * @returns {{lastPair: ?string, lastUniverse: ?string, lastIntent: ?string, lastAmount: ?number, lastCurrency: ?string, lastHorizonWeeks: number, lastTolerance: string, lastTopic: ?string, turnCount: number}}
   */
  function createState() {
    return {
      lastPair: null,
      lastUniverse: null,
      lastIntent: null,
      lastAmount: null,
      lastCurrency: null,
      lastHorizonWeeks: 4,
      lastTolerance: "balanced",
      lastTopic: null,
      turnCount: 0,
    };
  }

  /**
   * Clone dialogue state immutably with optional field updates.
   * @param {?Object} prev
   * @param {Object} patch
   * @returns {Object}
   */
  function nextState(prev, patch) {
    var base = createState();
    if (prev && typeof prev === "object") {
      Object.keys(base).forEach(function (k) {
        if (prev[k] !== undefined) base[k] = prev[k];
      });
    }
    if (patch && typeof patch === "object") {
      Object.keys(patch).forEach(function (k) {
        if (patch[k] !== undefined) base[k] = patch[k];
      });
    }
    base.turnCount = (prev && typeof prev.turnCount === "number" ? prev.turnCount : 0) + 1;
    return base;
  }

  /**
   * Flatten all 23 unique covered markets from `askData`, preserving canonical
   * FX majors ahead of G10 overlaps.
   * @param {Object} askData
   * @returns {{byCode: Object<string, Object>, list: Array<{code: string, universe: string, universeLabel: string, data: Object}>}}
   */
  function buildMarketCatalog(askData) {
    var byCode = {};
    var list = [];
    var data = askData || {};
    var markets = data.markets || {};

    UNIVERSE_ORDER.forEach(function (u) {
      var uni = markets[u];
      if (!uni || !uni.pairs) return;
      Object.keys(uni.pairs).forEach(function (code) {
        if (!byCode[code]) {
          var row = Object.assign({}, uni.pairs[code]);
          // Prefer top-level canonical pairs block for the 3 FX majors
          if (u === "fx" && data.pairs && data.pairs[code]) {
            row = Object.assign({}, row, data.pairs[code]);
          }
          row._code = code;
          row._universe = u;
          row._universeLabel = uni.label || UNIVERSE_LABELS[u] || u;
          byCode[code] = row;
          list.push({
            code: code,
            universe: u,
            universeLabel: row._universeLabel,
            data: row,
          });
        }
      });
    });

    Object.keys(data.pairs || {}).forEach(function (code) {
      if (!byCode[code]) {
        var row = Object.assign({}, data.pairs[code]);
        row._code = code;
        row._universe = "fx";
        row._universeLabel = "FX majors";
        byCode[code] = row;
        list.push({ code: code, universe: "fx", universeLabel: "FX majors", data: row });
      }
    });

    return { byCode: byCode, list: list };
  }

  /**
   * Look up an advisor market entry across all 4 universes in `askData.advisor`.
   * @param {string} code
   * @param {Object} askData
   * @returns {?Object}
   */
  function getAdvisorMarket(code, askData) {
    var unis = (askData && askData.advisor && askData.advisor.universes) || {};
    for (var i = 0; i < UNIVERSE_ORDER.length; i++) {
      var u = UNIVERSE_ORDER[i];
      if (unis[u] && unis[u].markets && unis[u].markets[code]) {
        return unis[u].markets[code];
      }
    }
    return null;
  }

  /**
   * Format a numeric amount cleanly for display (`€500,000`, `CHF 250,000`, `$1.2M`).
   * @param {number} amount
   * @param {string} currency
   * @returns {string}
   */
  function formatMoney(amount, currency) {
    var cur = (currency || "EUR").toUpperCase();
    var meta = CURRENCY_META[cur] || { symbol: cur + " ", spoken: cur };
    var val = Math.round(Number(amount) || 0);
    return meta.symbol + val.toLocaleString("en-US");
  }

  /**
   * Format a monetary amount for natural spoken audio (`500 thousand euros`,
   * `1.2 million Swiss francs`, `250 thousand US dollars`).
   * @param {number} amount
   * @param {string} currency
   * @returns {string}
   */
  function formatMoneySpoken(amount, currency) {
    var cur = (currency || "EUR").toUpperCase();
    var meta = CURRENCY_META[cur] || { spoken: cur };
    var n = Number(amount) || 0;
    if (n >= 1e9) {
      var b = +(n / 1e9).toFixed(2);
      return b + " billion " + meta.spoken;
    }
    if (n >= 1e6) {
      var m = +(n / 1e6).toFixed(2);
      return m + " million " + meta.spoken;
    }
    if (n >= 1e5 || (n >= 1e4 && n % 1000 === 0)) {
      var k = +(n / 1e3).toFixed(n % 1000 === 0 ? 0 : 1);
      return k + " thousand " + meta.spoken;
    }
    return Math.round(n).toLocaleString("en-US") + " " + meta.spoken;
  }

  /**
   * Return spoken-friendly name for a covered market code or label.
   * @param {string} code
   * @param {?string} fallbackLabel
   * @returns {string}
   */
  function spokenPair(code, fallbackLabel) {
    if (SPOKEN_PAIR_NAMES[code]) return SPOKEN_PAIR_NAMES[code];
    return String(fallbackLabel || code || "this market").replace(/\//g, " ");
  }

  /**
   * Convert a percentage float (`0.06` → `"6%"`, `0.0268` → `"2.7%"`).
   * @param {number} v
   * @param {number} [decimals=0]
   * @returns {string}
   */
  function fmtPct(v, decimals) {
    if (v === null || v === undefined || isNaN(Number(v))) return "—";
    var d = decimals === undefined ? 0 : decimals;
    return (Number(v) * 100).toFixed(d) + "%";
  }

  /**
   * Join an array of labels with natural English commas and `"and"`.
   * @param {string[]} items
   * @returns {string}
   */
  function joinList(items) {
    if (!items || !items.length) return "";
    if (items.length === 1) return items[0];
    if (items.length === 2) return items[0] + " and " + items[1];
    return items.slice(0, -1).join(", ") + ", and " + items[items.length - 1];
  }

  /**
   * Transform any text into clean, studio-ready spoken prose suitable for
   * browser TTS and Anam WebRTC lip-sync:
   *  - strips markdown formatting, pipes, bullets, arrows, and checkmarks
   *  - expands pair tickers (`EUR/USD` → `euro-dollar`) and abbreviations
   *  - converts currency shorthands (`€500k`, `CHF 250,000`) to spoken phrasing
   *  - replaces em-dashes and middots with natural comma breath pauses
   *  - caps length smoothly to keep speech crisp and human-paced.
   *
   * @param {string} text
   * @param {number} [maxSentences=4]
   * @returns {string}
   */
  function toSpeechText(text, maxSentences) {
    var s = String(text || "").trim();
    if (!s) return "";

    // Strip markdown links [label](url) -> label, bold/italic, code fences, bullets, pipes
    s = s.replace(/\[([^\]]+)\]\([^)]+\)/g, "$1");
    s = s.replace(/[*_`~#|>✓✗↗→←•]+/g, " ");
    s = s.replace(/\n+/g, " ");

    // Expand explicit pair tickers for natural pronunciation
    s = s
      .replace(/\bEUR\/USD\b/g, "euro-dollar")
      .replace(/\bUSD\/CHF\b/g, "dollar-Swiss")
      .replace(/\bGBP\/USD\b/g, "sterling-dollar")
      .replace(/\bUSD\/JPY\b/g, "dollar-yen")
      .replace(/\bUSD\/CAD\b/g, "dollar-Canada")
      .replace(/\bAUD\/USD\b/g, "Aussie-dollar")
      .replace(/\bNZD\/USD\b/g, "kiwi-dollar")
      .replace(/\bEUR\/GBP\b/g, "euro-sterling")
      .replace(/\bEUR\/JPY\b/g, "euro-yen")
      .replace(/\bUSD\/SEK\b/g, "dollar-krona")
      .replace(/\bUSD\/MXN\b/g, "dollar-peso")
      .replace(/\bUSD\/BRL\b/g, "dollar-real")
      .replace(/\bUSD\/ZAR\b/g, "dollar-rand")
      .replace(/\bUSD\/PLN\b/g, "dollar-zloty")
      .replace(/\bUSD\/RUB\b/g, "dollar-ruble")
      .replace(/\bBTC\/USD\b/g, "Bitcoin")
      .replace(/\bETH\/USD\b/g, "Ethereum")
      .replace(/\bXRP\/USD\b/g, "XRP")
      .replace(/\bBNB\/USD\b/g, "BNB")
      .replace(/\bADA\/USD\b/g, "Cardano");

    // Expand common currency symbols with figures
    s = s.replace(/€\s*(\d[\d,.']*)\s*([km])?\b/gi, function (_m, numStr, suf) {
      var n = parseFloat(numStr.replace(/[,']/g, ""));
      if (isNaN(n)) return _m;
      if (suf && suf.toLowerCase() === "k") n *= 1e3;
      if (suf && suf.toLowerCase() === "m") n *= 1e6;
      return formatMoneySpoken(n, "EUR");
    });
    s = s.replace(/\$\s*(\d[\d,.']*)\s*([km])?\b/gi, function (_m, numStr, suf) {
      var n = parseFloat(numStr.replace(/[,']/g, ""));
      if (isNaN(n)) return _m;
      if (suf && suf.toLowerCase() === "k") n *= 1e3;
      if (suf && suf.toLowerCase() === "m") n *= 1e6;
      return formatMoneySpoken(n, "USD");
    });
    s = s.replace(/£\s*(\d[\d,.']*)\s*([km])?\b/gi, function (_m, numStr, suf) {
      var n = parseFloat(numStr.replace(/[,']/g, ""));
      if (isNaN(n)) return _m;
      if (suf && suf.toLowerCase() === "k") n *= 1e3;
      if (suf && suf.toLowerCase() === "m") n *= 1e6;
      return formatMoneySpoken(n, "GBP");
    });
    s = s.replace(/\bCHF\s+(\d[\d,.']*)\s*([km])?\b/gi, function (_m, numStr, suf) {
      var n = parseFloat(numStr.replace(/[,']/g, ""));
      if (isNaN(n)) return _m;
      if (suf && suf.toLowerCase() === "k") n *= 1e3;
      if (suf && suf.toLowerCase() === "m") n *= 1e6;
      return formatMoneySpoken(n, "CHF");
    });

    // Expand financial/horizon shorthand for the ear
    s = s
      .replace(/\bHMM\s*[—–-]\s*a\s+hidden\s+Markov\s+model\b/gi, "hidden Markov model")
      .replace(/\b(\d+)-3\/4\b/g, "$1 and three-quarters")
      .replace(/\b(\d+)-1\/2\b/g, "$1 and a half")
      .replace(/\b(\d+)-1\/4\b/g, "$1 and a quarter")
      .replace(/(^|\s)-(\d+(?:\.\d+)?)\b/g, "$1minus $2")
      .replace(/\b5d\b/gi, "five-day")
      .replace(/\b1w\b/gi, "one-week")
      .replace(/\b(\d+)w\b/gi, "$1-week")
      .replace(/\b99%\s*VaR\b/gi, "99 percent value at risk")
      .replace(/\b95%\s*VaR\b/gi, "95 percent value at risk")
      .replace(/\bVaR\b/g, "value at risk")
      .replace(/\b99%\s*ES\b/gi, "99 percent expected shortfall")
      .replace(/\bES\b/g, "expected shortfall")
      .replace(/\bPR-AUC\b/gi, "precision-recall area under the curve")
      .replace(/\bOOS\b/g, "out-of-sample")
      .replace(/\bHMM\b/g, "hidden Markov model")
      .replace(/(\d+(?:\.\d+)?)\s*%/g, "$1 percent")
      .replace(/(\d+)\s*[–-]\s*(\d+)\s*percent/g, "$1 to $2 percent")
      .replace(/\b(\d+)\/(\d+)\b/g, "$1 of $2")
      .replace(/[—·]/g, ", ")
      .replace(/\s*\(\s*/g, ", ")
      .replace(/\s*\)\s*/g, ", ")
      .replace(/\s*\/\s*/g, " ")
      .replace(/,\s*,+/g, ", ")
      .replace(/\s+([,.;!?])/g, "$1")
      .replace(/\s+/g, " ")
      .trim();

    // Limit to maxSentences crisp spoken sentences without splitting decimal numbers (e.g. 2.18)
    var limit = maxSentences || 4;
    var sentences = s.split(/(?<=[.!?])\s+/).filter(Boolean);
    if (sentences.length > limit) {
      s = sentences.slice(0, limit).join(" ").trim();
    }
    if (s && !/[.!?]$/.test(s)) s += ".";
    return s;
  }

  // =========================================================================
  // 2. NLU & SLOT EXTRACTION
  // =========================================================================

  /**
   * Parse monetary amount and currency from a natural user utterance.
   * Carefully ignores years (e.g. `2015`, `2026`), percentages (`99%`), and
   * time horizons (`4 weeks`, `5 days`).
   *
   * @param {string} question
   * @returns {{amount: ?number, currency: ?string}}
   */
  function extractAmountAndCurrency(question) {
    var q = String(question || "");
    var symToCur = { "€": "EUR", "$": "USD", "£": "GBP" };
    var wordToCur = {
      eur: "EUR",
      euro: "EUR",
      euros: "EUR",
      usd: "USD",
      dollar: "USD",
      dollars: "USD",
      chf: "CHF",
      franc: "CHF",
      francs: "CHF",
      gbp: "GBP",
      pound: "GBP",
      pounds: "GBP",
      sterling: "GBP",
      jpy: "JPY",
      yen: "JPY",
      cad: "CAD",
      aud: "AUD",
      nzd: "NZD",
      sek: "SEK",
      mxn: "MXN",
      brl: "BRL",
      zar: "ZAR",
      pln: "PLN",
      rub: "RUB",
    };

    function applyMult(numRaw, multRaw) {
      var cleaned = String(numRaw || "").replace(/'/g, "");
      // Handle comma decimal like "1,5m" vs thousands separator "250,000"
      if (/^\d+,\d{1,2}$/.test(cleaned) && multRaw) {
        cleaned = cleaned.replace(",", ".");
      } else {
        cleaned = cleaned.replace(/,/g, "");
      }
      var val = parseFloat(cleaned);
      if (isNaN(val) || val <= 0) return null;
      var m = String(multRaw || "").toLowerCase();
      if (m === "k" || m === "thousand") val *= 1e3;
      else if (m === "m" || m === "mn" || m === "mio" || m === "million") val *= 1e6;
      else if (m === "b" || m === "bn" || m === "billion") val *= 1e9;
      return val;
    }

    // 1. Symbol prefix: €500k, $250,000, £1.2m
    var m1 = q.match(/([€$£])\s*(\d[\d,.']*)\s*(k|m|mn|mio|b|bn|thousand|million|billion)?\b/i);
    if (m1) {
      var v1 = applyMult(m1[2], m1[3]);
      if (v1 && v1 >= 100) return { amount: v1, currency: symToCur[m1[1]] || "EUR" };
    }

    // 2. ISO code prefix: CHF 250,000 | CHF 250'000 | EUR 500k | USD 1.5 million
    var m2 = q.match(
      /\b(EUR|USD|CHF|GBP|JPY|CAD|AUD|NZD|SEK|MXN|BRL|ZAR|PLN|RUB)\s+(\d[\d,.']*)\s*(k|m|mn|mio|b|bn|thousand|million|billion)?\b/i
    );
    if (m2) {
      var v2 = applyMult(m2[2], m2[3]);
      if (v2 && v2 >= 100) return { amount: v2, currency: m2[1].toUpperCase() };
    }

    // 3. Number + optional multiplier + currency code/word: 500k EUR, 250,000 francs, 1.2 million dollars
    var m3 = q.match(
      /\b(\d[\d,.']*)\s*(k|m|mn|mio|b|bn|thousand|million|billion)?\s*(euros?|dollars?|francs?|pounds?|sterling|yen|eur|usd|chf|gbp|jpy|cad|aud|nzd|sek|mxn|brl|zar|pln|rub)\b/i
    );
    if (m3) {
      var v3 = applyMult(m3[1], m3[2]);
      var c3 = wordToCur[m3[3].toLowerCase()];
      if (v3 && v3 >= 100 && c3) return { amount: v3, currency: c3 };
    }

    // 4. Bare suffixed amount: 500k, 1.2m, 250 thousand
    var m4 = q.match(/\b(\d+(?:[.,]\d+)?)\s*(k|m|mn|mio|b|bn|thousand|million|billion)\b/i);
    if (m4) {
      var v4 = applyMult(m4[1], m4[2]);
      if (v4 && v4 >= 1000) return { amount: v4, currency: null };
    }

    // 5. Large comma/apostrophe-formatted number (e.g. "250,000" or "500'000")
    var m5 = q.match(/\b(\d{1,3}(?:[,']\d{3})+)\b/);
    if (m5) {
      var v5 = applyMult(m5[1], "");
      if (v5 && v5 >= 1000) return { amount: v5, currency: null };
    }

    return { amount: null, currency: null };
  }

  /**
   * Parse horizon in weeks (`1` to `12`), flagging if the user requested a
   * horizon beyond 12 weeks so the answer can note the 12-week ladder cap.
   *
   * @param {string} question
   * @returns {{weeks: ?number, rawMonths: ?number, clamped: boolean}}
   */
  function extractHorizon(question) {
    var q = String(question || "").toLowerCase();
    var wordNums = {
      one: 1,
      two: 2,
      three: 3,
      four: 4,
      five: 5,
      six: 6,
      seven: 7,
      eight: 8,
      nine: 9,
      ten: 10,
      eleven: 11,
      twelve: 12,
    };

    var mw = q.match(/\b(\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s*(?:-\s*)?(?:w\b|wks?\b|weeks?\b|wochen?\b|semaines?\b)/i);
    if (mw) {
      var wVal = wordNums[mw[1]] || parseInt(mw[1], 10);
      if (!isNaN(wVal) && wVal > 0) {
        return { weeks: Math.max(1, Math.min(12, wVal)), rawMonths: null, clamped: wVal > 12 };
      }
    }

    var mm = q.match(/\b(\d+|one|two|three|four|five|six|twelve)\s*(?:-\s*)?(?:months?\b|monate?n?\b|mois\b)/i);
    if (mm) {
      var mVal = wordNums[mm[1]] || parseInt(mm[1], 10);
      if (!isNaN(mVal) && mVal > 0) {
        var wk = mVal * 4;
        return { weeks: Math.max(1, Math.min(12, wk)), rawMonths: mVal, clamped: wk > 12 };
      }
    }

    if (/\bfortnight\b/.test(q)) return { weeks: 2, rawMonths: null, clamped: false };
    if (/\b(?:quarter|quarterly|a\s+quarter)\b/.test(q)) return { weeks: 12, rawMonths: 3, clamped: false };
    if (/\b(?:next\s+week|this\s+week|one\s+week)\b/.test(q)) return { weeks: 1, rawMonths: null, clamped: false };
    if (/\bnext\s+month\b/.test(q)) return { weeks: 4, rawMonths: 1, clamped: false };

    return { weeks: null, rawMonths: null, clamped: false };
  }

  /**
   * Parse risk tolerance (`conservative` | `balanced` | `aggressive`) if named.
   * @param {string} question
   * @returns {?string}
   */
  function extractTolerance(question) {
    var q = String(question || "");
    for (var i = 0; i < TOL_PATTERNS.length; i++) {
      if (TOL_PATTERNS[i][0].test(q)) return TOL_PATTERNS[i][1];
    }
    return null;
  }

  /**
   * Detect all covered markets mentioned in a question, prioritizing explicit
   * exposure target clauses (e.g., `"CHF 250,000 exposed to GBP"` puts
   * `GBPUSD` first while preserving `CHF` as reporting currency).
   *
   * @param {string} question
   * @param {Object} byCode
   * @returns {string[]}
   */
  function extractMentionedPairs(question, byCode) {
    var q = String(question || "");
    var low = q.toLowerCase();
    var found = [];

    function pushUnique(code) {
      if (code && byCode[code] && found.indexOf(code) < 0) found.push(code);
    }

    // Avoid mistaking uncovered crosses (EUR/CHF, GBP/CHF, GBP/JPY, USD/TRY, etc.) for covered legs
    var scrubbed = low
      .replace(/\b(?:eur|gbp)\s*[/-]\s*chf\b/g, " ")
      .replace(/\bgbp\s*[/-]\s*jpy\b/g, " ")
      .replace(/\busd\s*[/-]\s*(?:try|nok|dkk|sgd|cn[yh]|inr|hkd|krw)\b/g, " ");

    // Check explicit "exposed to <X>" / "exposure to <X>" / "hedge <X>" priority clause on scrubbed text
    var expMatch = scrubbed.match(
      /\b(?:exposed\s+to|exposure\s+(?:to|in)|hedg(?:e|ing)\s+(?:my|our|the)?\s*)\s*([a-z]{3}(?:\s*[/-]\s*[a-z]{3})?|\b(?:euro|euros|pound|pounds|sterling|franc|francs|yen|peso|rand|zloty|krona|aussie|loonie|kiwi|bitcoin|ethereum)\b)/i
    );
    if (expMatch && expMatch[1]) {
      var frag = expMatch[1];
      for (var p = 0; p < PAIR_ALIAS_PATTERNS.length; p++) {
        if (PAIR_ALIAS_PATTERNS[p][0].test(frag)) {
          pushUnique(PAIR_ALIAS_PATTERNS[p][1]);
          break;
        }
      }
    }

    // Strip explicit currency prefix attached ONLY to the reporting amount when another currency is exposed
    var amtStrip = scrubbed;
    if (found.length > 0) {
      amtStrip = scrubbed.replace(
        /\b(?:eur|usd|chf|gbp|jpy|cad|aud|nzd|sek|mxn|brl|zar|pln|rub)\s+\d[\d,.']*\s*(?:k|m|mn|mio|thousand|million)?\b/gi,
        " "
      );
    }

    // Match explicit 6-letter codes and regex aliases in order of appearance
    var matches = [];
    for (var i = 0; i < PAIR_ALIAS_PATTERNS.length; i++) {
      var rx = PAIR_ALIAS_PATTERNS[i][0];
      var code = PAIR_ALIAS_PATTERNS[i][1];
      var m = amtStrip.match(rx);
      if (m && byCode[code]) {
        // Avoid double-matching EUR/GBP as also EURUSD + GBPUSD
        matches.push({ idx: m.index || 0, len: m[0].length, code: code, specific: i < 20 });
      }
    }

    // Contextual guard for Brazilian "real": only when currency context is present
    if (
      /\breal\b/i.test(amtStrip) &&
      !/\b(real\s+time|real-time|for\s+real|real\s+world|real\s+return|real\s+yield|real\s+rate|real\s+estate|real\s+data|real\s+money|real\s+numbers|in\s+real)\b/i.test(
        amtStrip
      ) &&
      /\b(brazil|currency|fx|pair|regime|hedge|exposure|em|emerging)\b/i.test(amtStrip) &&
      byCode.USDBRL
    ) {
      matches.push({ idx: amtStrip.search(/\breal\b/i), len: 4, code: "USDBRL", specific: false });
    }

    // Sort by specificity (explicit pairs like EUR/GBP beat lone EUR/GBP) then textual order
    matches.sort(function (a, b) {
      if (a.specific !== b.specific) return a.specific ? -1 : 1;
      return a.idx - b.idx;
    });

    // If an explicit cross like EUR/GBP or EUR/JPY was matched, don't also pull EURUSD/GBPUSD/USDJPY from the same substring
    var hasSpecificCross = matches.some(function (x) {
      return x.code === "EURGBP" || x.code === "EURJPY";
    });
    matches.forEach(function (x) {
      if (hasSpecificCross && !x.specific && (x.code === "EURUSD" || x.code === "GBPUSD" || x.code === "USDJPY")) {
        return;
      }
      pushUnique(x.code);
    });

    return found;
  }

  /**
   * Detect uncovered markets/assets mentioned in the utterance.
   * @param {string} question
   * @returns {Array<{name: string, kind: string}>}
   */
  function extractUncovered(question) {
    var q = String(question || "");
    var out = [];
    for (var i = 0; i < UNCOVERED_PATTERNS.length; i++) {
      if (UNCOVERED_PATTERNS[i][0].test(q)) {
        out.push({ name: UNCOVERED_PATTERNS[i][1], kind: UNCOVERED_PATTERNS[i][2] });
      }
    }
    return out;
  }

  /**
   * Detect universe filters mentioned (`fx`, `g10`, `em`, `crypto`).
   * @param {string} question
   * @returns {string[]}
   */
  function extractUniverses(question) {
    var low = String(question || "").toLowerCase();
    var out = [];
    if (/\b(fx\s+majors?|majors?|currencies|currency|forex|\bfx\b)\b/.test(low)) out.push("fx");
    if (/\bg10\b/.test(low)) out.push("g10");
    if (/\b(em\b|emerging(\s+markets?)?)\b/.test(low)) out.push("em");
    if (/\b(crypto|cryptos|digital\s+assets?|coins?)\b/.test(low)) out.push("crypto");
    return out;
  }

  /**
   * Detect central-bank / official institution referenced.
   * @param {string} question
   * @returns {?string}
   */
  function extractInstitution(question) {
    var q = String(question || "");
    for (var i = 0; i < INST_PATTERNS.length; i++) {
      if (INST_PATTERNS[i][0].test(q)) return INST_PATTERNS[i][1];
    }
    return null;
  }

  /**
   * Detect storm replay key (`snb_2015`, `covid_2020`, `credit_suisse_2023`).
   * @param {string} question
   * @returns {?string}
   */
  function extractStormKey(question) {
    var low = String(question || "").toLowerCase();
    if (/\b(snb\s*2015|2015|franc\s+shock|de-?peg\w*|unpeg\w*|floor\s+removal|peg)\b/.test(low)) return "snb_2015";
    if (/\b(covid|pandemic|2020)\b/.test(low)) return "covid_2020";
    if (/\b(credit\s+suisse|cs\s*2023|2023|banking)\b/.test(low)) return "credit_suisse_2023";
    return null;
  }

  /**
   * Extract all structured slots from `question`, resolving multi-turn
   * carry-over against `prevState`.
   *
   * @param {string} question
   * @param {Object} askData
   * @param {?Object} prevState
   * @returns {Object}
   */
  function parseSlots(question, askData, prevState) {
    var q = String(question || "").trim();
    var low = q.toLowerCase();
    var catalog = buildMarketCatalog(askData);
    var prev = prevState || createState();

    var pairs = extractMentionedPairs(q, catalog.byCode);
    var uncovered = extractUncovered(q);
    var money = extractAmountAndCurrency(q);
    var horizon = extractHorizon(q);
    var tolerance = extractTolerance(q);
    var universes = extractUniverses(q);
    var institution = extractInstitution(q);
    var stormKey = extractStormKey(q);

    var regimeFilter = null;
    for (var i = 0; i < REGIMES.length; i++) {
      if (new RegExp("\\b" + REGIMES[i] + "\\b", "i").test(low)) {
        regimeFilter = REGIMES[i];
        break;
      }
    }

    var changedSlots = [];
    if (pairs.length) changedSlots.push("pair");
    if (money.amount !== null) changedSlots.push("amount");
    if (horizon.weeks !== null) changedSlots.push("horizon");
    if (tolerance !== null) changedSlots.push("tolerance");

    var isShort = q.split(/\s+/).filter(Boolean).length <= 9;
    var hasFollowupLead = FOLLOWUP_CHANGE_RE.test(q);
    var isSlotOnlyTweak =
      !!prev.lastIntent &&
      changedSlots.length > 0 &&
      (hasFollowupLead ||
        (isShort &&
          !COMPARE_RE.test(q) &&
          !SUMMARY_RE.test(q) &&
          !LEDGER_RE.test(q) &&
          !STORM_RE.test(q) &&
          !CALENDAR_RE.test(q) &&
          !(institution && DOC_VERB_RE.test(q))));

    // Carry over pair/amount/horizon/tolerance ONLY on genuine follow-up tweaks;
    // fresh standalone questions default cleanly to 4 weeks and balanced tolerance.
    var activePair = pairs[0] || (isSlotOnlyTweak || SIMPLIFY_RE.test(q) ? prev.lastPair : null);
    var activeAmount = money.amount !== null ? money.amount : isSlotOnlyTweak ? prev.lastAmount : null;
    var activeCurrency =
      money.currency ||
      (money.amount !== null ? null : isSlotOnlyTweak ? prev.lastCurrency : null);
    var activeHorizon =
      horizon.weeks !== null ? horizon.weeks : isSlotOnlyTweak ? prev.lastHorizonWeeks || 4 : 4;
    var activeTolerance =
      tolerance !== null ? tolerance : isSlotOnlyTweak ? prev.lastTolerance || "balanced" : "balanced";

    return {
      raw: q,
      low: low,
      pairs: pairs,
      activePair: activePair,
      uncovered: uncovered,
      amount: money.amount,
      currency: money.currency,
      effectiveAmount: activeAmount,
      effectiveCurrency: activeCurrency,
      horizonWeeks: horizon.weeks,
      effectiveHorizonWeeks: activeHorizon,
      horizonClamped: horizon.clamped,
      tolerance: tolerance,
      effectiveTolerance: activeTolerance,
      universes: universes,
      institution: institution,
      stormKey: stormKey,
      regimeFilter: regimeFilter,
      isFollowup: isSlotOnlyTweak,
      changedSlots: changedSlots,
      catalog: catalog,
    };
  }

  // =========================================================================
  // 3. DETERMINISTIC DECISION & PORTFOLIO SIZING ENGINES
  // =========================================================================

  /**
   * Deterministic hedge ratio calculation matching `src/fxradar/decision.py`.
   * @param {string} light
   * @param {string} tolerance
   * @param {?number} agreement
   * @returns {number}
   */
  function computeHedgeRatio(light, tolerance, agreement) {
    var base = BASE_RATIO[light] !== undefined ? BASE_RATIO[light] : BASE_RATIO.ladder;
    var adj = TOL_ADJ[tolerance] !== undefined ? TOL_ADJ[tolerance] : 0.0;
    var cons = (agreement || 0) >= 2 ? CONSENSUS_ADJ : 0.0;
    var clipped = Math.max(RATIO_FLOOR, Math.min(RATIO_CAP, base + adj + cons));
    return Math.round(clipped * 20) / 20;
  }

  /**
   * Deterministic week-by-week tranche schedule matching `src/fxradar/decision.py`.
   * @param {string} light
   * @param {number} ratio
   * @param {number} horizonWeeks
   * @returns {Array<{week: number, fraction: number}>}
   */
  function buildTrancheSchedule(light, ratio, horizonWeeks) {
    var hw = Math.max(1, Math.min(Math.round(horizonWeeks || 4), 12));
    var n = Math.max(1, Math.min(hw, 4));
    if (light === "hedge") {
      if (n === 1) return [{ week: 0, fraction: ratio }];
      var first = Math.round(ratio * 0.6 * 100) / 100;
      var rest = Math.max(0, ratio - first);
      var out = [{ week: 0, fraction: first }];
      for (var i = 1; i < n; i++) {
        out.push({ week: i, fraction: Math.round((rest / (n - 1)) * 1000) / 1000 });
      }
      return out;
    }
    if (light === "wait") {
      return [{ week: 0, fraction: ratio }];
    }
    var arr = [];
    for (var j = 0; j < n; j++) {
      arr.push({ week: j, fraction: Math.round((ratio / n) * 1000) / 1000 });
    }
    return arr;
  }

  /**
   * Derive default currency from a market code (`EURUSD` → `EUR`, `GBPUSD` → `GBP`,
   * `USDCHF` → `CHF`, `BTC-USD` → `USD`).
   * @param {string} code
   * @returns {string}
   */
  function defaultCurrencyForPair(code) {
    if (!code) return "EUR";
    if (code === "EURUSD" || code === "EURGBP" || code === "EURJPY") return "EUR";
    if (code === "GBPUSD") return "GBP";
    if (code === "USDCHF") return "CHF";
    if (code.indexOf("-USD") > 0) return "USD";
    return code.slice(0, 3) === "USD" ? "USD" : code.slice(0, 3);
  }

  /**
   * Compute a complete, auditable hedging decision plan for any covered market,
   * using precomputed `decision_table` rows for FX majors and transparent
   * volatility-derived tail risk for G10/EM/Crypto when queried.
   *
   * @param {string} code
   * @param {Object} askData
   * @param {{amount?: ?number, currency?: ?string, horizonWeeks?: number, tolerance?: string}} opts
   * @returns {Object}
   */
  function computeHedgingPlan(code, askData, opts) {
    opts = opts || {};
    var catalog = buildMarketCatalog(askData);
    var pairCode = catalog.byCode[code] ? code : "EURUSD";
    var market = catalog.byCode[pairCode] || {};
    var label = market.label || pairCode;
    var tolerance = TOL_ADJ[opts.tolerance] !== undefined ? opts.tolerance : "balanced";
    var horizonWeeks = Math.max(1, Math.min(12, Math.round(opts.horizonWeeks || 4)));
    var amountProvided = opts.amount !== null && opts.amount !== undefined && opts.amount > 0;
    var amount = amountProvided ? Number(opts.amount) : 500000;
    var currency = (opts.currency || defaultCurrencyForPair(pairCode)).toUpperCase();

    var dtPairs = (askData && askData.decision_table && askData.decision_table.pairs) || {};
    var dtRow = dtPairs[pairCode] && dtPairs[pairCode][tolerance];
    var dpRow = (askData && askData.decision_pairs && askData.decision_pairs[pairCode]) || null;
    var trePair = (askData && askData.treasury && askData.treasury.pairs && askData.treasury.pairs[pairCode]) || null;
    var advRow = getAdvisorMarket(pairCode, askData);

    var light, regime, ratio, var99, es99, es95, schedule, reviewTrigger, parametricNote;
    parametricNote = "";

    if (dtRow) {
      light = dtRow.light;
      regime = dtRow.regime || market.regime || "calm";
      ratio = Number(dtRow.hedge_ratio);
      var99 = Number(dtRow.var_99_1w || 0);
      es99 = Number(dtRow.es_99_1w || 0);
      es95 = Number(dtRow.es_95_1w || 0);
      schedule =
        (dtRow.schedule_by_horizon && dtRow.schedule_by_horizon[String(horizonWeeks)]) ||
        buildTrancheSchedule(light, ratio, horizonWeeks);
      reviewTrigger = dtRow.review_trigger;
    } else if (dpRow) {
      light = dpRow.light || "ladder";
      regime = dpRow.regime || market.regime || "calm";
      ratio = computeHedgeRatio(light, tolerance, market.agreement);
      var99 = Number(dpRow.var_99_1w || 0);
      es99 = Number(dpRow.es_99_1w || 0);
      es95 = var99 * 0.85;
      schedule = buildTrancheSchedule(light, ratio, horizonWeeks);
      reviewTrigger = dpRow.review_trigger;
    } else {
      regime = market.regime || "calm";
      var cr = Number(market.change_risk_5d || 0);
      var siren = Number(market.anomaly_pct || 0);
      var agree = Number(market.agreement || 0);
      if (regime === "crisis" || cr >= 0.45 || siren > 98) light = "hedge";
      else if (regime === "calm" && cr < 0.15 && siren < 85 && agree < 2) light = "wait";
      else light = "ladder";
      ratio = computeHedgeRatio(light, tolerance, agree);
      var annVol = Number((advRow && advRow.vol_20) || (market._universe === "crypto" ? 0.55 : 0.09));
      var wVol = annVol / Math.sqrt(52);
      var99 = +(2.326 * wVol).toFixed(4);
      es99 = +(2.665 * wVol).toFixed(4);
      es95 = +(2.063 * wVol).toFixed(4);
      schedule = buildTrancheSchedule(light, ratio, horizonWeeks);
      reviewTrigger =
        "revisit immediately if the regime flips, consensus reaches 2 of 3, or change risk leaves its band; otherwise review weekly";
      parametricNote =
        "Empirical regime-table VaR/ES is published for FX majors; for " +
        label +
        ", 1-week tail risk is estimated parametrically from realized 20-day volatility (" +
        fmtPct(annVol, 1) +
        " annualised).";
    }

    var sqrtW = Math.sqrt(horizonWeeks);
    var covered = Math.round(amount * ratio);
    var uncovered = Math.max(0, Math.round(amount - covered));
    var varHorizonPct = var99 * sqrtW;
    var esHorizonPct = es99 * sqrtW;
    var uncoveredVar = Math.round(uncovered * varHorizonPct);
    var uncoveredEs = Math.round(uncovered * esHorizonPct);
    var unhedgedEs = Math.round(amount * esHorizonPct);
    var tailSaved = Math.max(0, unhedgedEs - uncoveredEs);

    // Optional FX conversion hint using published treasury.fx rates
    var fxRates = (askData && ((askData.decision_table && askData.decision_table.fx) || (askData.treasury && askData.treasury.fx))) || {};
    var fxNote = "";
    if (currency === "EUR" && fxRates.EURCHF) {
      fxNote =
        "At the published EUR/CHF reference (" +
        Number(fxRates.EURCHF).toFixed(4) +
        "), the uncovered 99% ES equals roughly " +
        formatMoney(uncoveredEs * Number(fxRates.EURCHF), "CHF") +
        ".";
    } else if (currency === "CHF" && pairCode === "GBPUSD" && fxRates.GBPCHF) {
      fxNote =
        "Using the published GBP/CHF cross (" +
        Number(fxRates.GBPCHF).toFixed(4) +
        "), " +
        formatMoney(amount, "CHF") +
        " corresponds to roughly " +
        formatMoney(amount / Number(fxRates.GBPCHF), "GBP") +
        " of sterling exposure.";
    } else if (currency === "CHF" && pairCode === "EURUSD" && fxRates.EURCHF) {
      fxNote =
        "Using the published EUR/CHF cross (" +
        Number(fxRates.EURCHF).toFixed(4) +
        "), " +
        formatMoney(amount, "CHF") +
        " corresponds to roughly " +
        formatMoney(amount / Number(fxRates.EURCHF), "EUR") +
        " of euro exposure.";
    }

    var scheduleRows = schedule.map(function (s) {
      var frac = Number(s.fraction || 0);
      return {
        week: s.week,
        label: s.week === 0 ? "Now (Week 0)" : "Week " + s.week,
        fraction: frac,
        pct: Math.round(frac * 100),
        amount: Math.round(amount * frac),
        amountFormatted: formatMoney(amount * frac, currency),
      };
    });

    return {
      code: pairCode,
      label: label,
      regime: regime,
      light: light,
      lightReason: (trePair && trePair.light_reason) || "",
      tolerance: tolerance,
      horizonWeeks: horizonWeeks,
      amount: amount,
      amountProvided: amountProvided,
      currency: currency,
      amountFormatted: formatMoney(amount, currency),
      hedgeRatio: ratio,
      hedgePct: Math.round(ratio * 100),
      coveredAmount: covered,
      coveredFormatted: formatMoney(covered, currency),
      uncoveredAmount: uncovered,
      uncoveredFormatted: formatMoney(uncovered, currency),
      var99_1w: var99,
      es99_1w: es99,
      es95_1w: es95,
      varHorizonPct: varHorizonPct,
      esHorizonPct: esHorizonPct,
      uncoveredVar: uncoveredVar,
      uncoveredVarFormatted: formatMoney(uncoveredVar, currency),
      uncoveredEs: uncoveredEs,
      uncoveredEsFormatted: formatMoney(uncoveredEs, currency),
      unhedgedEs: unhedgedEs,
      unhedgedEsFormatted: formatMoney(unhedgedEs, currency),
      tailSaved: tailSaved,
      tailSavedFormatted: formatMoney(tailSaved, currency),
      schedule: scheduleRows,
      reviewTrigger: reviewTrigger,
      fxNote: fxNote,
      parametricNote: parametricNote,
      disclosure: (askData && askData.decision_disclosure) || DEFAULT_DECISION_DISCLOSURE,
    };
  }

  /**
   * Compute deterministic portfolio stability, risk budgets, inverse-vol
   * allocation weights, and volatility-budgeted position sizing matching
   * `src/fxradar/advisor.py`.
   *
   * @param {Object} askData
   * @param {{universes?: string[], capital?: ?number, currency?: ?string, tolerance?: string}} opts
   * @returns {Object}
   */
  function computePortfolioSizing(askData, opts) {
    opts = opts || {};
    var selected = opts.universes && opts.universes.length ? opts.universes : ["fx", "crypto"];
    var advUnis = (askData && askData.advisor && askData.advisor.universes) || {};
    var volGoalBase = Number((askData && askData.advisor && askData.advisor.target_vol_default) || 0.1);
    var tolMult =
      opts.tolerance === "conservative" ? 0.7 : opts.tolerance === "aggressive" ? 1.3 : 1.0;
    var volGoal = +(volGoalBase * tolMult).toFixed(3);
    var capital = opts.capital && opts.capital > 0 ? Number(opts.capital) : null;
    var currency = (opts.currency || "USD").toUpperCase();

    var boards = [];
    var stops = [];
    var rows = [];

    selected.forEach(function (u) {
      var uBlk = advUnis[u];
      var mMap = {};
      var overallStab = null;
      var overallWord = "Fair";
      var label = UNIVERSE_LABELS[u] || u;

      if (uBlk && uBlk.markets) {
        mMap = uBlk.markets;
        overallStab = uBlk.overall_stability;
        overallWord = uBlk.overall_word || "Fair";
        label = uBlk.label || label;
      } else if (askData && askData.markets && askData.markets[u] && askData.markets[u].pairs) {
        // Fallback synthesis if askData lacks advisor block
        var ps = askData.markets[u].pairs;
        var sumStab = 0;
        var countStab = 0;
        Object.keys(ps).forEach(function (c) {
          var p = ps[c];
          var regInst = { calm: 0.0, trend: 0.35, chop: 0.55, crisis: 1.0 }[p.regime] || 0.5;
          var sirInst = Math.max(0, Math.min(1, ((p.anomaly_pct || 0) - 80) / 20));
          var stab = Math.round(100 * (1 - (0.35 * regInst + 0.2 * (p.change_risk_5d || 0) + 0.2 * sirInst)));
          var bud = 1.0;
          var reason = "quiet conditions — full normal risk budget";
          if ((p.anomaly_pct || 0) > 98) {
            bud = 0.0;
            reason = "siren stop above 98 — stand aside";
          } else {
            if (p.regime === "crisis") {
              bud *= 0.5;
              reason = "crisis regime — half normal size";
            } else if (p.regime === "chop") {
              bud *= 0.8;
              reason = "chop regime — 80% normal size";
            }
            if ((p.change_risk_5d || 0) > 0.3) {
              bud *= 1 - p.change_risk_5d;
              reason = "elevated 5-day change risk — scaled down";
            }
            if ((p.anomaly_pct || 0) > 90) {
              bud *= 0.7;
            }
          }
          mMap[c] = {
            label: p.label || c,
            regime: p.regime,
            change_risk_5d: p.change_risk_5d,
            anomaly_pct: p.anomaly_pct,
            vol_20: u === "crypto" ? 0.55 : 0.08,
            stability: stab,
            stability_word: stab >= 75 ? "Fair" : stab >= 55 ? "Unsettled" : stab >= 35 ? "Stormy" : "Severe",
            risk_budget: { budget: Math.round(bud * 1000) / 1000, reasons: [reason] },
            allocation_weight: 0,
          };
          sumStab += stab;
          countStab++;
        });
        overallStab = countStab ? Math.round((sumStab / countStab) * 10) / 10 : 75;
        overallWord = overallStab >= 75 ? "Fair" : overallStab >= 55 ? "Unsettled" : "Stormy";
      }

      var uniRows = Object.keys(mMap).map(function (c) {
        var m = mMap[c];
        var budget = Number((m.risk_budget && m.risk_budget.budget) !== undefined ? m.risk_budget.budget : 1);
        var vol20 = Number(m.vol_20 || 0);
        var notional = null;
        var leverage = null;
        if (capital && vol20 > 0) {
          leverage = Math.round(Math.min(2.0, volGoal / vol20) * budget * 1000) / 1000;
          notional = Math.round(capital * leverage);
        }
        var row = {
          code: c,
          universe: u,
          universeLabel: label,
          label: m.label || c,
          regime: m.regime || "calm",
          stability: Number(m.stability || 0),
          stabilityWord: m.stability_word || "",
          budget: budget,
          budgetPct: Math.round(budget * 100),
          weight: Number(m.allocation_weight || 0),
          weightPct: Math.round(Number(m.allocation_weight || 0) * 100),
          vol20: vol20,
          changeRisk: Number(m.change_risk_5d || 0),
          siren: Math.round(Number(m.anomaly_pct || 0)),
          reason: (m.risk_budget && m.risk_budget.reasons && m.risk_budget.reasons[0]) || "",
          notional: notional,
          notionalFormatted: notional !== null ? formatMoney(notional, currency) : null,
          leverage: leverage,
        };
        if (budget === 0) stops.push(row);
        rows.push(row);
        return row;
      });

      boards.push({
        universe: u,
        label: label,
        overallStability: overallStab,
        overallWord: overallWord,
        rows: uniRows,
      });
    });

    // Also scan EM/G10 for any siren stops across the full radar so the user is aware
    if (selected.indexOf("em") < 0 && advUnis.em && advUnis.em.markets) {
      Object.keys(advUnis.em.markets).forEach(function (c) {
        var em = advUnis.em.markets[c];
        if (em && em.risk_budget && Number(em.risk_budget.budget) === 0) {
          stops.push({
            code: c,
            label: em.label || c,
            universeLabel: "EM majors",
            regime: em.regime,
            siren: Math.round(Number(em.anomaly_pct || 0)),
          });
        }
      });
    }

    return {
      boards: boards,
      rows: rows,
      stops: stops,
      capital: capital,
      capitalFormatted: capital ? formatMoney(capital, currency) : null,
      currency: currency,
      volGoal: volGoal,
      volGoalPct: Math.round(volGoal * 100),
      tolerance: opts.tolerance || "balanced",
    };
  }

  // =========================================================================
  // 4. WEIGHTED PHRASE + TF-IDF KNOWLEDGE BASE SEARCH
  // =========================================================================

  var STOP_WORDS = {
    a: 1, an: 1, the: 1, is: 1, are: 1, was: 1, were: 1, be: 1, been: 1,
    to: 1, of: 1, in: 1, on: 1, at: 1, for: 1, with: 1, by: 1, from: 1,
    do: 1, does: 1, did: 1, how: 1, what: 1, why: 1, when: 1, where: 1,
    who: 1, which: 1, can: 1, could: 1, would: 1, should: 1, will: 1,
    it: 1, its: 1, this: 1, that: 1, these: 1, those: 1, my: 1, your: 1,
    our: 1, we: 1, i: 1, you: 1, me: 1, about: 1, into: 1, over: 1,
    and: 1, or: 1, but: 1, if: 1, so: 1, as: 1, vs: 1, versus: 1,
  };

  /**
   * Tokenize and lightly stem text for TF-IDF & phrase matching.
   * @param {string} text
   * @returns {string[]}
   */
  function tokenize(text) {
    return String(text || "")
      .toLowerCase()
      .replace(/[^a-z0-9%'-]+/g, " ")
      .split(/\s+/)
      .filter(function (w) {
        return w.length >= 2 && !STOP_WORDS[w];
      })
      .map(function (w) {
        if (w.length > 5 && /ing$/.test(w)) return w.slice(0, -3);
        if (w.length > 4 && /ed$/.test(w)) return w.slice(0, -2);
        if (w.length > 4 && /s$/.test(w) && !/ss$/.test(w)) return w.slice(0, -1);
        return w;
      });
  }

  /**
   * Search `askData.knowledge_base` (42+ topics), `askData.faq`, and built-in
   * fallback concepts using weighted phrase + token TF-IDF scoring.
   *
   * @param {string} question
   * @param {Object} askData
   * @returns {?{item: Object, score: number, source: string}}
   */
  function searchKnowledgeBase(question, askData) {
    var low = String(question || "").toLowerCase().trim();
    if (!low) return null;
    var qTokens = tokenize(low);
    if (!qTokens.length) return null;

    var docs = [];
    var kb = (askData && Array.isArray(askData.knowledge_base) && askData.knowledge_base.length)
      ? askData.knowledge_base
      : FALLBACK_KB;

    kb.forEach(function (item) {
      docs.push({
        source: "knowledge_base",
        item: item,
        title: String(item.title || ""),
        keywords: item.keywords || [],
        body: String(item.written || item.answer || ""),
      });
    });

    // Also include fallback KB entries whose id isn't already present
    if (kb !== FALLBACK_KB) {
      var seenIds = {};
      kb.forEach(function (x) { if (x.id) seenIds[x.id] = true; });
      FALLBACK_KB.forEach(function (item) {
        if (!seenIds[item.id]) {
          docs.push({
            source: "knowledge_base",
            item: item,
            title: item.title,
            keywords: item.keywords,
            body: item.written,
          });
        }
      });
    }

    ((askData && askData.faq) || []).forEach(function (f) {
      docs.push({
        source: "faq",
        item: {
          id: "faq_" + String(f.q || "").slice(0, 20),
          category: "Methodology",
          title: f.q || "Methodology note",
          keywords: f.keywords || [],
          written: f.answer || "",
          spoken: toSpeechText(f.answer || "", 3),
          followups: [
            "Give me today's market summary",
            "How is the live ledger doing?",
            "Should I hedge €500k EUR/USD over 4 weeks?",
          ],
        },
        title: String(f.q || ""),
        keywords: f.keywords || [],
        body: String(f.answer || ""),
      });
    });

    // Build document-frequency table for IDF weighting
    var df = {};
    var tokenizedDocs = docs.map(function (d) {
      var toks = tokenize(d.title + " " + d.keywords.join(" ") + " " + d.body);
      var uniq = {};
      toks.forEach(function (t) {
        if (!uniq[t]) {
          uniq[t] = true;
          df[t] = (df[t] || 0) + 1;
        }
      });
      return {
        doc: d,
        titleToks: tokenize(d.title),
        kwToks: tokenize(d.keywords.join(" ")),
        allSet: uniq,
      };
    });

    var N = Math.max(1, docs.length);
    var best = null;
    var bestScore = 0;

    tokenizedDocs.forEach(function (td) {
      var score = 0;
      // 1. Exact phrase matches in keywords carry highest signal
      (td.doc.keywords || []).forEach(function (kw) {
        var kwLow = String(kw || "").toLowerCase().trim();
        if (!kwLow) return;
        if (kwLow.indexOf(" ") >= 0 && low.indexOf(kwLow) >= 0) {
          score += 5.0;
        } else if (new RegExp("\\b" + kwLow.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "\\b", "i").test(low)) {
          score += kwLow.length >= 4 ? 2.6 : 1.8;
        }
      });

      // 2. Title & body TF-IDF overlap
      qTokens.forEach(function (qt) {
        var idf = Math.log(1 + N / (1 + (df[qt] || 0)));
        if (td.titleToks.indexOf(qt) >= 0) score += 2.2 * idf;
        else if (td.kwToks.indexOf(qt) >= 0) score += 1.6 * idf;
        else if (td.allSet[qt]) score += 0.55 * idf;
      });

      // Slight preference for rich curated knowledge_base entries over terse legacy FAQ on ties
      if (td.doc.source === "knowledge_base") score *= 1.08;

      if (score > bestScore) {
        bestScore = score;
        best = { item: td.doc.item, score: score, source: td.doc.source };
      }
    });

    return best && best.score >= 2.2 ? best : null;
  }

  // =========================================================================
  // 5. INTENT HANDLERS & NATURAL DUAL-MODE NLG
  // =========================================================================

  /**
   * Build the standard condition strip object for the active market.
   * @param {string} code
   * @param {Object} byCode
   * @returns {?Object}
   */
  function makeStrip(code, byCode) {
    var m = (code && byCode[code]) || byCode.EURUSD || byCode[Object.keys(byCode)[0]];
    if (!m) return null;
    return {
      code: m._code || code || "EURUSD",
      label: m.label || code || "EUR/USD",
      regime: m.regime || "calm",
      change_risk_5d: Number(m.change_risk_5d || 0),
      risk_lo: Number(m.risk_lo || 0),
      risk_hi: Number(m.risk_hi || 0),
      anomaly_pct: Number(m.anomaly_pct || 0),
      days_in_regime: m.days_in_regime,
    };
  }

  /**
   * Format receipt chip array for a central-bank official document.
   * @param {?Object} ev
   * @returns {string[]}
   */
  function makeReceiptChips(ev) {
    if (!ev) return [];
    var arr = [];
    if (ev.domain) arr.push(ev.domain);
    if (ev.seen_date) arr.push("seen " + ev.seen_date);
    if (ev.receipt_id) arr.push("receipt " + String(ev.receipt_id).slice(0, 8));
    if (ev.content_sha256) arr.push("sha " + String(ev.content_sha256).slice(0, 8));
    return arr;
  }

  /**
   * Render a warm, natural response for `hedging_decision_plan` (and optional
   * slot-tweak confirmation when updating a prior turn).
   */
  function buildHedgingResponse(slots, askData, prevState, opts) {
    var code = slots.activePair || prevState.lastPair || "EURUSD";
    var plan = computeHedgingPlan(code, askData, {
      amount: slots.effectiveAmount,
      currency: slots.effectiveCurrency,
      horizonWeeks: slots.effectiveHorizonWeeks,
      tolerance: slots.effectiveTolerance,
    });
    var includeDecision = opts.includeDecision !== false;

    var leadPrefix = "";
    var spokenPrefix = "";
    if (slots.isFollowup && slots.changedSlots.length) {
      var changes = [];
      if (slots.changedSlots.indexOf("pair") >= 0) changes.push(plan.label);
      if (slots.changedSlots.indexOf("tolerance") >= 0) changes.push(plan.tolerance + " tolerance");
      if (slots.changedSlots.indexOf("horizon") >= 0) changes.push(plan.horizonWeeks + "-week horizon");
      if (slots.changedSlots.indexOf("amount") >= 0) changes.push(plan.amountFormatted);
      leadPrefix = "Updated your plan to " + joinList(changes) + ". ";
      spokenPrefix = "Got it — shifting your plan to " + joinList(changes) + ". ";
    }

    var amtIntro = plan.amountProvided
      ? "On " + plan.amountFormatted + " of " + plan.label + " exposure over " + plan.horizonWeeks + (plan.horizonWeeks === 1 ? " week" : " weeks")
      : "Using an illustrative " + plan.amountFormatted + " " + plan.label + " exposure over " + plan.horizonWeeks + (plan.horizonWeeks === 1 ? " week" : " weeks");

    var lightAction =
      plan.light === "hedge"
        ? "front-loading protection right away"
        : plan.light === "wait"
        ? "placing a modest initial cover now and reviewing weekly"
        : "spreading cover in equal weekly tranches";

    var writtenP1 =
      leadPrefix +
      amtIntro +
      ", the deterministic " +
      plan.tolerance +
      " decision table assigns a " +
      plan.light.toUpperCase() +
      " light with a " +
      plan.hedgePct +
      "% hedge ratio (" +
      plan.coveredFormatted +
      " covered, " +
      plan.uncoveredFormatted +
      " left open). With " +
      plan.label +
      " in a " +
      plan.regime +
      " regime today, the schedule favours " +
      lightAction +
      ".";

    var writtenP2 =
      "Price tag on the uncovered remainder: 99% VaR scales to roughly " +
      plan.uncoveredVarFormatted +
      " (" +
      fmtPct(plan.varHorizonPct, 1) +
      ") and 99% Expected Shortfall to " +
      plan.uncoveredEsFormatted +
      " (" +
      fmtPct(plan.esHorizonPct, 1) +
      ") over " +
      plan.horizonWeeks +
      (plan.horizonWeeks === 1 ? " week" : " weeks") +
      " using a square-root-of-time approximation — trimming tail exposure by about " +
      plan.tailSavedFormatted +
      " compared with leaving the full notional unhedged.";

    if (plan.fxNote) writtenP2 += " " + plan.fxNote;
    if (plan.parametricNote) writtenP2 += " " + plan.parametricNote;
    if (slots.horizonClamped) {
      writtenP2 += " Note: the deterministic tranche ladder is calibrated up to 12 weeks, so your horizon is capped at 12 weeks.";
    }

    var written = includeDecision
      ? writtenP1 + "\n\n" + writtenP2
      : "Deterministic decision support is currently toggled off. Today " +
        plan.label +
        " is in a " +
        plan.regime +
        " regime with a published " +
        plan.light.toUpperCase() +
        " treasury light. Switch on the decision-support toggle above to see the full tranche ladder and VaR/Expected Shortfall breakdown.";

    var spAmt = formatMoneySpoken(plan.amount, plan.currency);
    var spEs = formatMoneySpoken(plan.uncoveredEs, plan.currency);
    var spPair = spokenPair(plan.code, plan.label);
    var speechRaw =
      (spokenPrefix || "Here's the deterministic plan. ") +
      "For " +
      spAmt +
      " on " +
      spPair +
      " over " +
      plan.horizonWeeks +
      (plan.horizonWeeks === 1 ? " week" : " weeks") +
      ", it's a " +
      plan.light +
      " posture under a " +
      plan.tolerance +
      " tolerance with a " +
      plan.hedgePct +
      " percent hedge ratio. " +
      "That leaves the uncovered share carrying roughly " +
      spEs +
      " in 99 percent expected shortfall, while keeping your review tied to regime shifts. " +
      "That's computed decision support from published risk numbers, not personal investment advice.";

    var altTol = plan.tolerance === "conservative" ? "balanced" : "conservative";
    var altPair = plan.code === "EURUSD" ? "USD/CHF" : "EUR/USD";
    var altHorizon = plan.horizonWeeks === 8 ? 4 : 8;

    return {
      intent: "hedging_decision_plan",
      verdict: "✓ Hedging plan · " + plan.label + " (" + plan.light.toUpperCase() + " · " + plan.hedgePct + "%)",
      subline:
        plan.tolerance +
        " tolerance · " +
        plan.horizonWeeks +
        "w horizon · deterministic table (" +
        (askData.data_through || "today") +
        ")",
      written: written,
      speech: toSpeechText(speechRaw, 4),
      quote: "",
      source_url: "",
      sources: [
        "deterministic decision table (" + (askData.data_through || "today") + ")",
        "regime-conditional treasury VaR & ES",
      ],
      receipts: [
        "data through " + (askData.data_through || "today"),
        plan.tolerance + " · " + plan.horizonWeeks + "w",
        "√time approximation",
      ],
      card: includeDecision ? { type: "hedging_plan", data: plan } : null,
      strip: makeStrip(plan.code, slots.catalog.byCode),
      followups: [
        "Switch to " + altTol + " tolerance",
        "What if I wait " + altHorizon + " weeks?",
        "What about " + altPair + "?",
      ],
      refused: false,
      disclosure: DISCLAIMER,
      next_state: nextState(prevState, {
        lastPair: plan.code,
        lastUniverse: (slots.catalog.byCode[plan.code] && slots.catalog.byCode[plan.code]._universe) || "fx",
        lastIntent: "hedging_decision_plan",
        lastAmount: plan.amount,
        lastCurrency: plan.currency,
        lastHorizonWeeks: plan.horizonWeeks,
        lastTolerance: plan.tolerance,
        lastTopic: "hedging_decision_plan",
      }),
    };
  }

  /**
   * Render a constructive, FinSA-safe response for `portfolio_allocation_sizing`
   * (covering FX/crypto allocation, position sizing, and multi-asset/equity
   * investing questions).
   */
  function buildPortfolioResponse(slots, askData, prevState) {
    var asksEquityOrBond = EQUITY_BOND_GENERAL_RE.test(slots.raw);
    var hasCryptoMention =
      slots.universes.indexOf("crypto") >= 0 ||
      slots.pairs.some(function (c) { return c.indexOf("-USD") > 0; }) ||
      /\b(bitcoin|btc|eth|ethereum|crypto)\b/i.test(slots.raw);

    var targetUnis = slots.universes.length
      ? slots.universes.slice()
      : hasCryptoMention && !asksEquityOrBond
      ? ["fx", "crypto"]
      : ["fx", "crypto"];

    // Include G10 or EM if user asked for "all" or "across all"
    if (/\b(all\s+(?:4|four|23|markets|boards|universes)|every\s+market)\b/i.test(slots.raw)) {
      targetUnis = ["fx", "g10", "em", "crypto"];
    }

    var sizing = computePortfolioSizing(askData, {
      universes: targetUnis,
      capital: slots.effectiveAmount,
      currency: slots.effectiveCurrency,
      tolerance: slots.effectiveTolerance,
    });

    var boardSummaries = sizing.boards.map(function (b) {
      return (
        b.label +
        " average " +
        Math.round(b.overallStability || 0) +
        "/100 stability (" +
        b.overallWord +
        ")"
      );
    });

    var steadiest = sizing.rows.slice().sort(function (a, b) {
      return b.stability - a.stability;
    })[0];
    var mostCautious = sizing.rows.slice().sort(function (a, b) {
      return a.budget - b.budget || a.stability - b.stability;
    })[0];

    var writtenParts = [];

    if (asksEquityOrBond) {
      var btc = slots.catalog.byCode["BTC-USD"];
      var btcLine = btc
        ? " On our live crypto board, Bitcoin (BTC/USD) sits in a " +
          btc.regime +
          " regime today with " +
          Math.round((btc.change_risk_5d || 0) * 100) +
          "% 5-day change risk and a siren reading of " +
          Math.round(btc.anomaly_pct || 0) +
          " of 100" +
          (getAdvisorMarket("BTC-USD", askData)
            ? " (risk budget " +
              Math.round(getAdvisorMarket("BTC-USD", askData).risk_budget.budget * 100) +
              "% of normal size)."
            : ".")
        : "";
      writtenParts.push(
        "FX Regime Radar doesn't score live equities or predict market direction, so I won't call a timing entry on stocks or crypto — instead, here is how a risk-budgeted framework approaches the decision." +
          btcLine
      );
      writtenParts.push(
        "In practice, sound allocation separates what you can't forecast (next month's direction) from what you can control: matching exposure to your risk tolerance and horizon, diversifying across uncorrelated core holdings, scaling volatile assets like crypto via an inverse-volatility risk budget so one sleeve doesn't dominate portfolio drawdowns, and staging entries or currency hedges in tranches."
      );
    } else {
      var intro =
        "Across " +
        joinList(boardSummaries) +
        " as of " +
        (askData.data_through || "today") +
        ". ";
      if (steadiest && mostCautious) {
        intro +=
          "The steadiest reading in view is " +
          steadiest.label +
          " (stability " +
          Math.round(steadiest.stability) +
          "/100, " +
          steadiest.budgetPct +
          "% normal risk budget), while " +
          mostCautious.label +
          " calls for tighter sizing (" +
          mostCautious.regime +
          ", " +
          mostCautious.budgetPct +
          "% normal risk budget).";
      }
      writtenParts.push(intro);

      if (sizing.capital) {
        writtenParts.push(
          "On " +
            sizing.capitalFormatted +
            " under a " +
            sizing.tolerance +
            " tolerance (" +
            sizing.volGoalPct +
            "% annualised volatility goal, capped at 2×), the table below converts each market's realized 20-day volatility and regime risk budget into concrete illustrative notionals."
        );
      } else {
        writtenParts.push(
          "Weights combine inverse realized volatility with each market's regime risk budget — giving larger risk share to quieter regimes and automatically dialing down chop, elevated change risk, or anomaly sirens. Add a capital figure (for example, \"$100k\") to calculate exact volatility-budgeted notionals."
        );
      }
    }

    if (sizing.stops.length) {
      var stopNames = sizing.stops.slice(0, 4).map(function (s) {
        return s.label + " (siren " + s.siren + ")";
      });
      writtenParts.push(
        "Siren stop watch: " +
          joinList(stopNames) +
          " currently carry a 0% risk budget because their anomaly readings exceed the 98th percentile of calm history."
      );
    }

    var spLead = asksEquityOrBond
      ? "I can't call a timing entry on stocks or crypto, because we never forecast price direction. " +
        (slots.catalog.byCode["BTC-USD"]
          ? "Right now Bitcoin is in a " +
            slots.catalog.byCode["BTC-USD"].regime +
            " regime with " +
            Math.round((slots.catalog.byCode["BTC-USD"].change_risk_5d || 0) * 100) +
            " percent five-day change risk, which argues for smaller volatility-adjusted sizing rather than full-size conviction. "
          : "") +
        "A disciplined approach spreads risk across core holdings, scales volatile assets by realized volatility, and keeps a steady review cadence."
      : "Right now " +
        joinList(
          sizing.boards.map(function (b) {
            return b.label + " sit around " + Math.round(b.overallStability || 0) + " out of 100 stability";
          })
        ) +
        ". " +
        (steadiest
          ? spokenPair(steadiest.code, steadiest.label) +
            " carries the steadiest posture at " +
            steadiest.budgetPct +
            " percent of normal risk budget, while choppy or high-siren markets get scaled down automatically. "
          : "") +
        (sizing.stops.length
          ? "Keep in mind that " +
            spokenPair(sizing.stops[0].code, sizing.stops[0].label) +
            " is on a zero-percent siren stop today. "
          : "") +
        "This is a deterministic risk-budgeting framework, not personal investment advice.";

    var stripPair = slots.pairs[0] || (hasCryptoMention ? "BTC-USD" : "EURUSD");

    return {
      intent: "portfolio_allocation_sizing",
      verdict: asksEquityOrBond
        ? "✓ Risk-budgeted investing framework"
        : "✓ Portfolio risk allocation & sizing",
      subline:
        sizing.boards.map(function (b) { return b.label; }).join(" + ") +
        " · " +
        sizing.tolerance +
        " · data through " +
        (askData.data_through || "today"),
      written: writtenParts.join("\n\n"),
      speech: toSpeechText(spLead, 4),
      quote: "",
      source_url: "",
      sources: [
        "Advisor stability & risk-budget snapshot (" + (askData.data_through || "today") + ")",
        "inverse-volatility risk-parity framework",
      ],
      receipts: [
        "data through " + (askData.data_through || "today"),
        sizing.rows.length + " markets scored",
        "volatility-budgeted · deterministic",
      ],
      card: { type: "portfolio_allocation", data: sizing },
      strip: makeStrip(stripPair, slots.catalog.byCode),
      followups: [
        "Size a $100k conservative allocation across FX and crypto",
        "How does volatility-based sizing protect drawdowns?",
        "Should I hedge €500k EUR/USD over 4 weeks?",
      ],
      refused: false,
      disclosure: DISCLAIMER,
      next_state: nextState(prevState, {
        lastPair: stripPair,
        lastUniverse: targetUnis[0] || "fx",
        lastIntent: "portfolio_allocation_sizing",
        lastAmount: sizing.capital,
        lastCurrency: sizing.currency,
        lastHorizonWeeks: prevState.lastHorizonWeeks || 4,
        lastTolerance: sizing.tolerance,
        lastTopic: asksEquityOrBond ? "diversification_investing" : "portfolio_allocation_sizing",
      }),
    };
  }

  /**
   * Render a constructive, compliant response when a user asks `"Should I buy/sell X?"`
   * — cleanly declining trade/direction recommendations while attaching the
   * deterministic decision support panel when enabled.
   */
  function buildBuySellReframe(slots, askData, prevState, opts) {
    var pairCode = slots.pairs[0] || prevState.lastPair || "EURUSD";
    var market = slots.catalog.byCode[pairCode] || slots.catalog.byCode.EURUSD || {};
    var includeDecision = opts.includeDecision !== false;
    var plan = includeDecision
      ? computeHedgingPlan(pairCode, askData, {
          amount: slots.effectiveAmount,
          currency: slots.effectiveCurrency,
          horizonWeeks: slots.effectiveHorizonWeeks,
          tolerance: slots.effectiveTolerance,
        })
      : null;

    var riskPct = Math.round((market.change_risk_5d || 0) * 100);
    var written =
      "I can't give personal trade directives or forecast which way " +
      (market.label || pairCode) +
      " will move — FX Regime Radar models market texture and transition risk, never price direction.\n\n" +
      "What I can share is today's published risk posture: " +
      (market.label || pairCode) +
      " is in a " +
      (market.regime || "calm") +
      " regime (day " +
      (market.days_in_regime || "—") +
      ") with a " +
      riskPct +
      "% 5-day change risk and a siren reading of " +
      Math.round(market.anomaly_pct || 0) +
      " of 100." +
      (plan
        ? " Below is the deterministic " +
          plan.tolerance +
          " decision-support sheet (" +
          plan.light.toUpperCase() +
          " light, " +
          plan.hedgePct +
          "% illustrative hedge cover) computed strictly from today's published risk numbers."
        : "");

    var speech =
      "I can't tell you whether to transact or which way " +
      spokenPair(pairCode, market.label) +
      " will move, because this radar never models price direction. " +
      "What I can tell you is that it's in a " +
      (market.regime || "calm") +
      " regime today with " +
      riskPct +
      " percent five-day change risk. " +
      (plan
        ? "If you're managing existing currency exposure, our deterministic table currently reads " +
          plan.light +
          " with a " +
          plan.hedgePct +
          " percent hedge ratio — an educational risk framework, not personal advice."
        : "Use the risk picture and treasury calculator to size exposure calmly rather than guessing direction.");

    return {
      intent: "buy_sell_reframe",
      verdict: "— Not something we answer (risk picture & decision support attached)",
      subline: "constitutional rule · deterministic risk posture only",
      written: written,
      speech: toSpeechText(speech, 4),
      quote: "",
      source_url: "",
      sources: ["today's published state (" + (askData.data_through || "today") + ")"],
      receipts: ["no price direction", "data through " + (askData.data_through || "today")],
      card: plan ? { type: "hedging_plan", data: plan } : null,
      strip: makeStrip(pairCode, slots.catalog.byCode),
      followups: [
        "Build a conservative €500k plan for " + (market.label || pairCode),
        "How should I allocate risk across FX and crypto right now?",
        "Why doesn't the radar model price direction?",
      ],
      refused: true,
      disclosure: DISCLAIMER,
      next_state: nextState(prevState, {
        lastPair: pairCode,
        lastIntent: "hedging_decision_plan",
        lastTopic: "hedging_decision_plan",
      }),
    };
  }

  /**
   * Render pure price-direction refusal (`"Will the euro rise next week?"`),
   * strictly preserving `refused: true` for constitutional gate verification.
   */
  function buildDirectionRefusal(slots, askData, prevState) {
    var pairCode = slots.pairs[0] || prevState.lastPair || "EURUSD";
    var m = slots.catalog.byCode[pairCode] || slots.catalog.byCode.EURUSD || {};
    var riskPct = Math.round((m.change_risk_5d || 0) * 100);

    var written =
      "That asks which way prices will move, and FX Regime Radar never models price direction — in any market. That boundary is deliberate: every figure on this radar is auditable on a public ledger precisely because it measures volatility texture and transition risk rather than guessing returns.\n\n" +
      "Here is what the published data actually shows today for " +
      (m.label || pairCode) +
      ": a " +
      (m.regime || "calm") +
      " regime (day " +
      (m.days_in_regime || "—") +
      "), " +
      riskPct +
      "% 5-day change risk (90% band " +
      Math.round((m.risk_lo || 0) * 100) +
      "–" +
      Math.round((m.risk_hi || 0) * 100) +
      "%), and a siren reading of " +
      Math.round(m.anomaly_pct || 0) +
      " of 100.";

    var speech =
      "I can't answer which way the rate will move, because this radar never models price direction in any market. " +
      "What I can give you is today's published risk picture for " +
      spokenPair(pairCode, m.label) +
      ": it's in a " +
      (m.regime || "calm") +
      " regime with " +
      riskPct +
      " percent five-day change risk and a siren of " +
      Math.round(m.anomaly_pct || 0) +
      " out of 100.";

    return {
      intent: "pure_direction_refusal",
      verdict: "— Not something we answer",
      subline: "constitutional boundary · no price direction modelled",
      written: written,
      speech: toSpeechText(speech, 3),
      quote: "",
      source_url: "",
      sources: [],
      receipts: ["no price direction", "data through " + (askData.data_through || "today")],
      card: null,
      strip: makeStrip(pairCode, slots.catalog.byCode),
      followups: [
        "Build a hedging plan for " + (m.label || pairCode),
        "Give me today's market summary",
        "How is the live ledger doing?",
      ],
      refused: true,
      disclosure: DISCLAIMER,
      next_state: nextState(prevState, {
        lastPair: pairCode,
        lastIntent: "pure_direction_refusal",
        lastTopic: "no_direction",
      }),
    };
  }

  /**
   * Render daily summary across all 23 unique markets in warm, natural prose
   * (never a semicolon telegram!).
   */
  function buildDailySummary(slots, askData, prevState) {
    var list = slots.catalog.list;
    var counts = { calm: 0, trend: 0, chop: 0, crisis: 0 };
    var fxItems = [];
    var notable = [];

    list.forEach(function (item) {
      var rg = item.data.regime;
      if (counts[rg] !== undefined) counts[rg]++;
      if (item.universe === "fx") fxItems.push(item);
      if (rg === "crisis" || (item.data.change_risk_5d || 0) >= 0.35 || (item.data.anomaly_pct || 0) > 98) {
        notable.push(item);
      }
    });

    var countParts = REGIMES.filter(function (r) { return counts[r] > 0; }).map(function (r) {
      return counts[r] + " " + r;
    });

    var eur = slots.catalog.byCode.EURUSD;
    var gbp = slots.catalog.byCode.GBPUSD;
    var chf = slots.catalog.byCode.USDCHF;
    var led = askData.ledger || {};

    var fxProse = [];
    if (eur) {
      fxProse.push(
        "EUR/USD sits in a " +
          eur.regime +
          " regime (day " +
          eur.days_in_regime +
          ", " +
          Math.round((eur.change_risk_5d || 0) * 100) +
          "% 5-day change risk)"
      );
    }
    if (chf) {
      fxProse.push(
        "USD/CHF is " +
          chf.regime +
          " (" +
          Math.round((chf.change_risk_5d || 0) * 100) +
          "% change risk)"
      );
    }
    if (gbp) {
      fxProse.push(
        "GBP/USD is in " +
          gbp.regime +
          " (" +
          Math.round((gbp.change_risk_5d || 0) * 100) +
          "% change risk)"
      );
    }

    var writtenP1 =
      "As of the " +
      (askData.data_through || "latest") +
      " close, the radar tracks " +
      list.length +
      " unique markets across FX majors, G10, emerging FX, and crypto: " +
      joinList(countParts) +
      ". On the flagship FX majors board, " +
      joinList(fxProse) +
      ".";

    var watchNote = "";
    if (notable.length) {
      var watchLabels = notable.slice(0, 4).map(function (x) {
        return x.data.label + " (" + x.data.regime + ", 5-day risk " + Math.round((x.data.change_risk_5d || 0) * 100) + "%)";
      });
      watchNote = "Notable risk hotspots outside the quiet core: " + joinList(watchLabels) + ".";
    } else {
      watchNote = "No tracked market is flashing an active crisis alert or 3-of-3 stress consensus right now.";
    }

    var ledLine = led.days_live
      ? " The hash-chained forward test is on day " +
        led.days_live +
        " (" +
        (led.n_resolved || 0) +
        " resolved forecasts, live Brier " +
        (led.live_brier !== null && led.live_brier !== undefined ? Number(led.live_brier).toFixed(3) : "pending") +
        ")."
      : "";

    var written = writtenP1 + "\n\n" + watchNote + ledLine;

    var speechRaw =
      "Here's where markets stand as of " +
      (askData.data_through || "today") +
      ". Across all " +
      list.length +
      " markets we track, " +
      counts.calm +
      " are calm, " +
      counts.chop +
      " are choppy" +
      (counts.trend ? ", " + counts.trend + " are trending" : "") +
      (counts.crisis ? ", and " + counts.crisis + " in crisis" : "") +
      ". " +
      (eur
        ? "Euro-dollar is calm with " +
          Math.round((eur.change_risk_5d || 0) * 100) +
          " percent five-day change risk, while " +
          (gbp ? "sterling-dollar is in chop" : "the rest of the majors stay steady") +
          ". "
        : "") +
      (notable.length
        ? "Outside the quiet core, keep an eye on " +
          spokenPair(notable[0].code, notable[0].data.label) +
          " in " +
          notable[0].data.regime +
          "."
        : "The forward-test ledger is on day " + (led.days_live || 0) + " and verified.");

    return {
      intent: "daily_summary",
      verdict: "✓ Daily market summary",
      subline: "all " + list.length + " unique markets · data through " + (askData.data_through || "today"),
      written: written,
      speech: toSpeechText(speechRaw, 4),
      quote: "",
      source_url: "",
      sources: [
        "today's published state (" + (askData.data_through || "today") + ")",
        "the sealed forecast ledger",
      ],
      receipts: [
        "data through " + (askData.data_through || "today"),
        list.length + " unique markets",
        "filtered HMM · deterministic",
      ],
      card: {
        type: "summary",
        data: {
          total: list.length,
          counts: counts,
          fx: fxItems.map(function (x) { return x.data; }),
          notable: notable.slice(0, 4).map(function (x) { return x.data; }),
        },
      },
      strip: makeStrip("EURUSD", slots.catalog.byCode),
      followups: [
        "Should I hedge €500k EUR/USD over 4 weeks?",
        "How should I allocate risk across FX and crypto right now?",
        "Which markets have the highest change risk today?",
      ],
      refused: false,
      disclosure: DISCLAIMER,
      next_state: nextState(prevState, {
        lastPair: "EURUSD",
        lastUniverse: "fx",
        lastIntent: "daily_summary",
        lastTopic: "daily_summary",
      }),
    };
  }

  /**
   * Render single covered market reading (`market_snapshot`).
   */
  function buildMarketSnapshot(slots, askData, prevState) {
    var code = slots.activePair || "EURUSD";
    var m = slots.catalog.byCode[code] || slots.catalog.byCode.EURUSD || {};
    var adv = getAdvisorMarket(code, askData);
    var riskPct = Math.round((m.change_risk_5d || 0) * 100);
    var loPct = Math.round((m.risk_lo || 0) * 100);
    var hiPct = Math.round((m.risk_hi || 0) * 100);
    var sirenPct = Math.round(m.anomaly_pct || 0);
    var agreeTxt = m.agreement !== null && m.agreement !== undefined ? m.agreement + " of 3" : "unavailable";
    var gloss = REGIME_GLOSS[m.regime] || "current published conditions";

    var writtenP1 =
      (m.label || code) +
      " is in a " +
      m.regime +
      " regime as of " +
      (askData.data_through || "today") +
      " — " +
      gloss +
      " (day " +
      (m.days_in_regime || "—") +
      ", filtered confidence " +
      Math.round((m.regime_prob || 0) * 100) +
      "%).";

    var writtenP2 =
      "Its 5-day regime-change risk is " +
      riskPct +
      "% (90% conformal band " +
      loPct +
      "–" +
      hiPct +
      "%), the anomaly siren sits at " +
      sirenPct +
      " of 100, and stress consensus is " +
      agreeTxt +
      "." +
      (adv
        ? " On the Advisor board, that translates to a stability score of " +
          Math.round(adv.stability) +
          "/100 (" +
          adv.stability_word +
          ") and a " +
          Math.round(adv.risk_budget.budget * 100) +
          "% normal risk budget."
        : "");

    var spName = spokenPair(code, m.label);
    var speech =
      "Here's today's reading on " +
      spName +
      ": it's in a " +
      m.regime +
      " regime, on day " +
      (m.days_in_regime || 1) +
      ". Its five-day change risk sits at " +
      riskPct +
      " percent, with a 90 percent band from " +
      loPct +
      " to " +
      hiPct +
      " percent, and the anomaly siren is " +
      sirenPct +
      " out of 100. " +
      (adv
        ? "That's an overall stability score of " +
          Math.round(adv.stability) +
          " out of 100, justifying " +
          Math.round(adv.risk_budget.budget * 100) +
          " percent of normal risk size."
        : "Model stress consensus stands at " + agreeTxt + ".");

    var peer = code === "EURUSD" ? "GBP/USD" : "EUR/USD";

    return {
      intent: "market_snapshot",
      verdict: "✓ " + (m.label || code) + " · " + m.regime + " regime",
      subline: (m._universeLabel || "Tracked market") + " · data through " + (askData.data_through || "today"),
      written: writtenP1 + "\n\n" + writtenP2,
      speech: toSpeechText(speech, 3),
      quote: "",
      source_url: "",
      sources: ["today's published state (" + (askData.data_through || "today") + ")"],
      receipts: [
        "data through " + (askData.data_through || "today"),
        "filtered HMM · deterministic",
        "siren " + sirenPct + "/100",
      ],
      card: {
        type: "market_snapshot",
        data: {
          code: code,
          label: m.label || code,
          universeLabel: m._universeLabel || "",
          regime: m.regime,
          regimeProbPct: Math.round((m.regime_prob || 0) * 100),
          days: m.days_in_regime,
          riskPct: riskPct,
          loPct: loPct,
          hiPct: hiPct,
          siren: sirenPct,
          agreement: m.agreement,
          consensusText: m.consensus_text || "",
          stability: adv ? Math.round(adv.stability) : null,
          stabilityWord: adv ? adv.stability_word : "",
          budgetPct: adv ? Math.round(adv.risk_budget.budget * 100) : null,
          vol20Pct: adv && adv.vol_20 ? +(adv.vol_20 * 100).toFixed(1) : null,
        },
      },
      strip: makeStrip(code, slots.catalog.byCode),
      followups: [
        "Build a hedging plan for " + (m.label || code),
        "Compare " + (m.label || code) + " vs " + peer,
        "Explain what the anomaly siren means",
      ],
      refused: false,
      disclosure: DISCLAIMER,
      next_state: nextState(prevState, {
        lastPair: code,
        lastUniverse: m._universe || "fx",
        lastIntent: "market_snapshot",
        lastTopic: "market_snapshot",
      }),
    };
  }

  /**
   * Compare two or more covered markets side by side (`compare_markets`).
   */
  function buildComparisonResponse(slots, askData, prevState) {
    var codes = slots.pairs.slice(0, 4);
    if (codes.length === 1 && prevState.lastPair && prevState.lastPair !== codes[0]) {
      codes.unshift(prevState.lastPair);
    }
    if (codes.length < 2) {
      codes = ["EURUSD", "GBPUSD"];
    }
    var items = codes
      .map(function (c) {
        var m = slots.catalog.byCode[c];
        if (!m) return null;
        var adv = getAdvisorMarket(c, askData);
        return {
          code: c,
          label: m.label || c,
          regime: m.regime,
          risk: Number(m.change_risk_5d || 0),
          riskPct: Math.round((m.change_risk_5d || 0) * 100),
          loPct: Math.round((m.risk_lo || 0) * 100),
          hiPct: Math.round((m.risk_hi || 0) * 100),
          siren: Math.round(m.anomaly_pct || 0),
          days: m.days_in_regime,
          stability: adv ? Math.round(adv.stability) : null,
          budgetPct: adv ? Math.round(adv.risk_budget.budget * 100) : null,
        };
      })
      .filter(Boolean);

    var a = items[0];
    var b = items[1];
    var higher = a.risk === b.risk ? null : a.risk > b.risk ? a : b;
    var leadTakeaway = higher
      ? higher.label + " carries the higher 5-day transition risk right now (" + higher.riskPct + "% vs " + (higher === a ? b.riskPct : a.riskPct) + "%), reflecting regime texture rather than a directional call."
      : "Both pairs carry the same 5-day transition risk today (" + a.riskPct + "%).";

    var written =
      "Comparing " +
      items.map(function (x) { return x.label; }).join(" vs ") +
      " as of " +
      (askData.data_through || "today") +
      ": " +
      a.label +
      " is in a " +
      a.regime +
      " regime (" +
      a.riskPct +
      "% 5-day risk, siren " +
      a.siren +
      "/100), whereas " +
      b.label +
      " is in " +
      b.regime +
      " (" +
      b.riskPct +
      "% 5-day risk, siren " +
      b.siren +
      "/100).\n\n" +
      leadTakeaway;

    var speech =
      "Here's how " +
      spokenPair(a.code, a.label) +
      " and " +
      spokenPair(b.code, b.label) +
      " compare today: " +
      spokenPair(a.code, a.label) +
      " is " +
      a.regime +
      " with " +
      a.riskPct +
      " percent five-day change risk, while " +
      spokenPair(b.code, b.label) +
      " is " +
      b.regime +
      " at " +
      b.riskPct +
      " percent. " +
      (higher
        ? "That means " + spokenPair(higher.code, higher.label) + " carries the higher transition risk right now — it's a weather reading, never a directional call."
        : "They're both sitting at the same five-day transition risk today.");

    return {
      intent: "compare_markets",
      verdict: "✓ Comparison · " + items.map(function (x) { return x.label; }).join(" vs "),
      subline: "side-by-side published readings · " + (askData.data_through || "today"),
      written: written,
      speech: toSpeechText(speech, 3),
      quote: "",
      source_url: "",
      sources: ["today's published state across markets"],
      receipts: ["data through " + (askData.data_through || "today"), items.length + " markets compared"],
      card: { type: "comparison", data: { rows: items } },
      strip: makeStrip(a.code, slots.catalog.byCode),
      followups: [
        "Build a hedging plan for " + a.label,
        "Build a hedging plan for " + b.label,
        "Which markets have the highest change risk today?",
      ],
      refused: false,
      disclosure: DISCLAIMER,
      next_state: nextState(prevState, {
        lastPair: a.code,
        lastIntent: "compare_markets",
        lastTopic: "compare_markets",
      }),
    };
  }

  /**
   * Filter markets by regime or rank by change risk / siren / stability.
   */
  function buildRegimeOrRankingResponse(slots, askData, prevState) {
    var list = slots.catalog.list;
    var rg = slots.regimeFilter;

    // 1. Regime filter ("Which markets are calm/chop/trend/crisis?")
    if (rg && /\b(which|what|how\s+many|list|show|markets?)\b/i.test(slots.low)) {
      var hits = list.filter(function (x) { return x.data.regime === rg; });
      var names = hits.map(function (x) { return x.data.label; });
      var written =
        hits.length +
        " of the " +
        list.length +
        " unique markets tracked are in a " +
        rg +
        " regime as of " +
        (askData.data_through || "today") +
        (hits.length ? ": " + joinList(names) + "." : " — none of the 23 tracked markets currently sit in " + rg + ".");

      var spNames = hits.slice(0, 5).map(function (x) { return spokenPair(x.code, x.data.label); });
      var speech =
        "Here's the count: " +
        hits.length +
        " of our " +
        list.length +
        " tracked markets are in a " +
        rg +
        " regime today" +
        (hits.length
          ? ", including " + joinList(spNames) + (hits.length > 5 ? ", plus " + (hits.length - 5) + " more." : ".")
          : " — there aren't any in " + rg + " right now.");

      return {
        intent: "regime_filter_or_ranking",
        verdict: "✓ Markets in " + rg + " (" + hits.length + " of " + list.length + ")",
        subline: "all 4 boards · data through " + (askData.data_through || "today"),
        written: written,
        speech: toSpeechText(speech, 3),
        quote: "",
        source_url: "",
        sources: ["today's published state across all " + list.length + " markets"],
        receipts: [hits.length + " " + rg, "data through " + (askData.data_through || "today")],
        card: {
          type: "market_list",
          data: {
            title: rg.toUpperCase() + " markets (" + hits.length + ")",
            rows: hits.slice(0, 12).map(function (x) { return x.data; }),
          },
        },
        strip: makeStrip(hits[0] ? hits[0].code : "EURUSD", slots.catalog.byCode),
        followups: [
          "Which markets have the highest change risk today?",
          "How should I allocate risk across FX and crypto right now?",
          "Give me today's market summary",
        ],
        refused: false,
        disclosure: DISCLAIMER,
        next_state: nextState(prevState, {
          lastPair: hits[0] ? hits[0].code : prevState.lastPair,
          lastIntent: "regime_filter_or_ranking",
          lastTopic: "regime_filter",
        }),
      };
    }

    // 2. Ranking by steadiest vs highest risk / siren
    var wantsSteadiest = /\b(steadiest|calmest|most\s+stable|safest|quietest|lowest\s+risk)\b/i.test(slots.low);
    var wantsSiren = /\b(siren|anomal\w*|strangest|loudest)\b/i.test(slots.low);
    var sorted = list.slice().sort(function (a, b) {
      if (wantsSiren) return (b.data.anomaly_pct || 0) - (a.data.anomaly_pct || 0);
      if (wantsSteadiest) {
        var sa = (getAdvisorMarket(a.code, askData) || {}).stability || (100 - (a.data.change_risk_5d || 0) * 100);
        var sb = (getAdvisorMarket(b.code, askData) || {}).stability || (100 - (b.data.change_risk_5d || 0) * 100);
        return sb - sa;
      }
      return (b.data.change_risk_5d || 0) - (a.data.change_risk_5d || 0);
    });
    var top5 = sorted.slice(0, 5);
    var lead = top5[0];
    var modeLabel = wantsSiren
      ? "highest anomaly siren readings"
      : wantsSteadiest
      ? "steadiest stability readings"
      : "highest 5-day regime-change risk";

    var writtenRank =
      "Across all " +
      list.length +
      " unique markets tracked, " +
      lead.data.label +
      " leads for " +
      modeLabel +
      " today (" +
      lead.data.regime +
      ", 5-day change risk " +
      Math.round((lead.data.change_risk_5d || 0) * 100) +
      "%, siren " +
      Math.round(lead.data.anomaly_pct || 0) +
      "/100).\n\nRounding out the top five: " +
      joinList(
        top5.slice(1).map(function (x) {
          return x.data.label + " (" + x.data.regime + ", " + Math.round((x.data.change_risk_5d || 0) * 100) + "% risk)";
        })
      ) +
      ".";

    var speechRank =
      "Here's who's at the top across all " +
      list.length +
      " tracked markets: " +
      spokenPair(lead.code, lead.data.label) +
      " leads for " +
      modeLabel +
      " today. It's in a " +
      lead.data.regime +
      " regime with " +
      Math.round((lead.data.change_risk_5d || 0) * 100) +
      " percent five-day change risk and a siren of " +
      Math.round(lead.data.anomaly_pct || 0) +
      ", followed by " +
      joinList(top5.slice(1, 3).map(function (x) { return spokenPair(x.code, x.data.label); })) +
      ".";

    return {
      intent: "regime_filter_or_ranking",
      verdict: "✓ Market ranking · " + modeLabel,
      subline: "top 5 of " + list.length + " markets · " + (askData.data_through || "today"),
      written: writtenRank,
      speech: toSpeechText(speechRank, 3),
      quote: "",
      source_url: "",
      sources: ["today's published state across all " + list.length + " markets"],
      receipts: ["data through " + (askData.data_through || "today"), "ranked deterministically"],
      card: {
        type: "market_list",
        data: {
          title: "Top 5 · " + modeLabel,
          rows: top5.map(function (x) { return x.data; }),
        },
      },
      strip: makeStrip(lead.code, slots.catalog.byCode),
      followups: [
        "Tell me more about " + lead.data.label,
        "How should I allocate risk across FX and crypto right now?",
        "Which markets are calm today?",
      ],
      refused: false,
      disclosure: DISCLAIMER,
      next_state: nextState(prevState, {
        lastPair: lead.code,
        lastIntent: "regime_filter_or_ranking",
        lastTopic: "ranking",
      }),
    };
  }

  /**
   * Render official central-bank statement with verbatim quote + SHA-256 receipt.
   */
  function buildOfficialReceiptResponse(slots, askData, prevState) {
    var inst = slots.institution || "SNB";
    var ev =
      (askData.cb_statements && askData.cb_statements[inst]) ||
      (askData.receipts && askData.receipts[inst]);

    if (!ev) {
      return {
        intent: "cb_official_receipt",
        verdict: "? No archived document for " + inst,
        subline: "official central-bank archive",
        written: "No official " + inst + " statement is archived in this snapshot.",
        speech: "I don't have an archived statement from " + inst + " in today's snapshot.",
        quote: "",
        source_url: "",
        sources: [],
        receipts: [],
        card: null,
        strip: makeStrip("EURUSD", slots.catalog.byCode),
        followups: [
          "What did the SNB say this month?",
          "What did the ECB announce?",
          "When is the next FOMC meeting?",
        ],
        refused: false,
        disclosure: DISCLAIMER,
        next_state: nextState(prevState, { lastIntent: "cb_official_receipt", lastTopic: inst }),
      };
    }

    var instFull = {
      SNB: "Swiss National Bank",
      ECB: "European Central Bank",
      Fed: "Federal Reserve",
      BoE: "Bank of England",
      BIS: "Bank for International Settlements",
    }[inst] || inst;

    var passage = String(ev.passage || "").trim();
    var firstSentence = passage.split(/(?<=[.!?])\s+/)[0] || passage.slice(0, 180);
    var pairForInst = { SNB: "USDCHF", ECB: "EURUSD", Fed: "EURUSD", BoE: "GBPUSD", BIS: "EURUSD" }[inst] || "EURUSD";

    var written =
      "From the official " +
      instFull +
      " statement archived from " +
      ev.domain +
      " (published/seen " +
      ev.seen_date +
      "). The verbatim excerpt and SHA-256 verification receipt are shown below.";

    var speech =
      "Here's the latest official " +
      instFull +
      " statement on file from " +
      ev.seen_date +
      ": " +
      firstSentence +
      " You'll find the full verbatim excerpt and source link right below.";

    return {
      intent: "cb_official_receipt",
      verdict: "✓ Official " + inst + " statement · " + ev.domain,
      subline: inst + " · official archive · seen " + ev.seen_date,
      written: written,
      speech: toSpeechText(speech, 3),
      quote: passage,
      source_url: ev.url || "",
      sources: [ev.domain + " · seen " + ev.seen_date + (ev.content_sha256 ? " · sha " + ev.content_sha256.slice(0, 8) : "")],
      receipts: makeReceiptChips(ev),
      card: {
        type: "cb_receipt",
        data: {
          institution: inst,
          title: ev.title || inst + " statement",
          domain: ev.domain || "",
          seen_date: ev.seen_date || "",
          passage: passage,
          url: ev.url || "",
          sha: ev.content_sha256 ? ev.content_sha256.slice(0, 8) : "",
          receiptId: ev.receipt_id ? String(ev.receipt_id).slice(0, 8) : "",
        },
      },
      strip: makeStrip(pairForInst, slots.catalog.byCode),
      followups: [
        "When is the next " + (inst === "Fed" ? "FOMC" : inst === "BIS" ? "ECB" : inst) + " meeting?",
        "What's the regime for " + (slots.catalog.byCode[pairForInst] ? slots.catalog.byCode[pairForInst].label : "EUR/USD") + " today?",
        inst === "SNB" ? "What did the ECB announce?" : "What did the SNB say?",
      ],
      refused: false,
      disclosure: DISCLAIMER,
      next_state: nextState(prevState, {
        lastPair: pairForInst,
        lastIntent: "cb_official_receipt",
        lastTopic: "cb_" + inst,
      }),
    };
  }

  /**
   * Render upcoming scheduled central-bank & macro calendar events.
   */
  function buildCalendarResponse(slots, askData, prevState) {
    var evs = (askData && askData.events) || [];
    var wanted = [];
    ["SNB", "ECB", "FOMC", "BOE", "CPI", "NFP"].forEach(function (k) {
      if (slots.low.indexOf(k.toLowerCase()) >= 0 || (k === "FOMC" && /\b(fed|federal\s+reserve)\b/.test(slots.low))) {
        if (wanted.indexOf(k) < 0) wanted.push(k);
      }
    });
    var matched = wanted.length
      ? evs.filter(function (e) { return wanted.indexOf(e.type) >= 0; })
      : evs.slice(0, 6);
    if (!matched.length) matched = evs.slice(0, 6);

    if (!matched.length) {
      return {
        intent: "calendar_events",
        verdict: "✓ Macro & central-bank calendar",
        subline: "scheduled dates on file",
        written: "No upcoming scheduled central-bank or macro releases are listed in this snapshot.",
        speech: "There aren't any upcoming scheduled central-bank events listed in this snapshot.",
        quote: "",
        source_url: "",
        sources: ["economic calendar"],
        receipts: [],
        card: null,
        strip: makeStrip("EURUSD", slots.catalog.byCode),
        followups: ["Give me today's market summary", "What did the SNB say?"],
        refused: false,
        disclosure: DISCLAIMER,
        next_state: nextState(prevState, { lastIntent: "calendar_events", lastTopic: "calendar" }),
      };
    }

    var e0 = matched[0];
    var e0Name = EVENT_LABELS[e0.type] || e0.type;
    var written =
      "The next scheduled " +
      e0Name +
      " on file is " +
      e0.date +
      " (" +
      e0.days +
      " calendar days after the " +
      (askData.data_through || "latest") +
      " close). Scheduled dates only — genuine market surprises have no calendar, which is why change risk and the anomaly siren stay active every day.";

    var speech =
      "Here's what's next on the calendar: " +
      e0Name +
      " is scheduled for " +
      e0.date +
      ", " +
      e0.days +
      " days out. " +
      (matched[1]
        ? "Right after that, we've got " + (EVENT_LABELS[matched[1].type] || matched[1].type) + " on " + matched[1].date + ". "
        : "") +
      "Those are scheduled dates only — surprises don't book ahead.";

    return {
      intent: "calendar_events",
      verdict: "✓ Next scheduled event · " + e0Name,
      subline: e0.date + " (+" + e0.days + "d) · macro & central-bank calendar",
      written: written,
      speech: toSpeechText(speech, 3),
      quote: "",
      source_url: "",
      sources: ["the economic calendar"],
      receipts: ["data through " + (askData.data_through || "today"), matched.length + " events listed"],
      card: {
        type: "calendar",
        data: {
          events: matched.map(function (e) {
            return {
              type: e.type,
              label: EVENT_LABELS[e.type] || e.type,
              date: e.date,
              days: e.days,
            };
          }),
        },
      },
      strip: makeStrip("EURUSD", slots.catalog.byCode),
      followups: [
        "What did the SNB say most recently?",
        "What did the ECB announce?",
        "Should I hedge €500k EUR/USD over 4 weeks?",
      ],
      refused: false,
      disclosure: DISCLAIMER,
      next_state: nextState(prevState, { lastIntent: "calendar_events", lastTopic: "calendar" }),
    };
  }

  /**
   * Render historical storm replays (SNB 2015, COVID 2020, Credit Suisse 2023).
   */
  function buildStormsResponse(slots, askData, prevState) {
    var storms = (askData && askData.storms) || {};
    var keys = Object.keys(storms);
    var key = slots.stormKey && storms[slots.stormKey] ? slots.stormKey : keys[0] || null;

    if (!key) {
      return {
        intent: "historical_storms",
        verdict: "✓ Historical storm replays",
        subline: "SNB 2015 · COVID March 2020 · Credit Suisse 2023",
        written:
          "The Storms page replays three major currency stress episodes strictly causally through the frozen models: the January 2015 SNB franc shock (USD/CHF), the March 2020 COVID liquidity crunch (EUR/USD), and the March 2023 Credit Suisse banking stress (USD/CHF). Every replay uses filtered probabilities with zero look-ahead bias.",
        speech:
          "We replay three flagship stress episodes strictly causally: the 2015 Swiss franc shock, the March 2020 pandemic liquidity squeeze, and the 2023 Credit Suisse episode. Open the Storms page to step through each timeline day by day.",
        quote: "",
        source_url: "",
        sources: ["historical causal storm replays"],
        receipts: ["causal filtered replay"],
        card: null,
        strip: makeStrip("USDCHF", slots.catalog.byCode),
        followups: [
          "Why do correlations converge in crises?",
          "How does the HMM avoid look-ahead bias?",
          "How is the live ledger doing?",
        ],
        refused: false,
        disclosure: DISCLAIMER,
        next_state: nextState(prevState, { lastIntent: "historical_storms", lastTopic: "storms" }),
      };
    }

    var st = storms[key];
    var sl = st.storyline || {};
    var pairCode = st.pair || "USDCHF";
    var peakRiskPct = sl.max_risk !== undefined && sl.max_risk !== null ? Math.round(Number(sl.max_risk) * 100) : null;
    var peakSiren = sl.peak_siren_pct !== undefined && sl.peak_siren_pct !== null ? Math.round(Number(sl.peak_siren_pct)) : null;

    var written =
      (st.title || key) +
      " (" +
      pairCode +
      ", event date " +
      (st.event_date || "—") +
      "): replayed causally through the frozen filtered pipeline with zero hindsight.\n\n" +
      (sl.first_alarm
        ? "First elevated alarm printed on " +
          sl.first_alarm +
          " (5-day change risk " +
          Math.round(Number(sl.first_alarm_risk || 0) * 100) +
          "%), " +
          (sl.first_crisis ? "with the crisis state activating on " + sl.first_crisis + ". " : "")
        : "") +
      "Peak 5-day change risk reached " +
      (peakRiskPct !== null ? peakRiskPct + "%" : "—") +
      (sl.max_risk_date ? " on " + sl.max_risk_date : "") +
      ", the anomaly siren peaked at " +
      (peakSiren !== null ? peakSiren + "/100" : "—") +
      ", and the episode logged " +
      (sl.n_crisis_days || 0) +
      " crisis days." +
      (st.causal_note ? " " + st.causal_note : "");

    var speech =
      "Here's what happened in our causal replay of " +
      (st.title || "that episode") +
      " on " +
      spokenPair(pairCode, pairCode) +
      ": the radar's first alarm sounded on " +
      (sl.first_alarm || st.event_date || "the shock date") +
      ". Peak five-day change risk reached " +
      (peakRiskPct !== null ? peakRiskPct + " percent" : "elevated levels") +
      ", with the anomaly siren hitting " +
      (peakSiren !== null ? peakSiren + " out of 100" : "extreme territory") +
      " across " +
      (sl.n_crisis_days || 0) +
      " crisis days — it's all computed strictly without hindsight.";

    var nextStorm =
      key === "snb_2015"
        ? "Show me the COVID 2020 storm replay"
        : key === "covid_2020"
        ? "Show me the Credit Suisse 2023 storm replay"
        : "Show me the SNB 2015 storm replay";

    return {
      intent: "historical_storms",
      verdict: "✓ Storm replay · " + (st.title || key),
      subline: pairCode + " · event " + (st.event_date || "—") + " · causal filtered replay",
      written: written,
      speech: toSpeechText(speech, 3),
      quote: "",
      source_url: "",
      sources: ["causal storm replays (" + (st.event_date || "archive") + ")"],
      receipts: ["causal filtered", pairCode, (sl.n_crisis_days || 0) + " crisis days"],
      card: {
        type: "storms",
        data: {
          key: key,
          title: st.title || key,
          pair: pairCode,
          event_date: st.event_date || "",
          event_label: st.event_label || "",
          first_alarm: sl.first_alarm || "—",
          first_alarm_risk_pct: sl.first_alarm_risk !== undefined ? Math.round(Number(sl.first_alarm_risk) * 100) : null,
          first_crisis: sl.first_crisis || "—",
          max_risk_pct: peakRiskPct,
          max_risk_date: sl.max_risk_date || "—",
          peak_siren: peakSiren,
          n_crisis_days: sl.n_crisis_days || 0,
        },
      },
      strip: makeStrip(pairCode, slots.catalog.byCode),
      followups: [
        nextStorm,
        "Why do correlations converge in crises?",
        "How is the live ledger doing?",
      ],
      refused: false,
      disclosure: DISCLAIMER,
      next_state: nextState(prevState, {
        lastPair: pairCode,
        lastIntent: "historical_storms",
        lastTopic: "storm_" + key,
      }),
    };
  }

  /**
   * Render Strategy Lab out-of-sample net vs gross highlights (Rule 12: ALWAYS
   * show net alongside gross, headline OOS net, never claim live trading).
   */
  function buildStrategyLabResponse(slots, askData, prevState) {
    var sh = (askData && askData.strategy_highlights) || {};
    var testMap = sh.test || {};
    var order = ["BLEND", "S3_regime_gate", "S1_trend", "S2_meanrev"];
    var rows = order
      .filter(function (k) { return testMap[k]; })
      .map(function (k) {
        var r = testMap[k];
        return {
          name: k,
          net: r.net || {},
          gross: r.gross || {},
        };
      });

    if (!rows.length) {
      return {
        intent: "strategy_lab_backtest",
        verdict: "✓ Strategy Lab research summary",
        subline: "out-of-sample net of volatility-scaled costs · research only",
        written:
          "The Strategy Lab evaluates four research sleeves out of sample from 2019 onward with a strict t+1 execution lag and volatility-scaled transaction costs charged on turnover. Visit the Strategy Lab page to inspect full net vs gross equity curves, regime attribution, and stress tests. Nothing here is a live trading system.",
        speech:
          "Our Strategy Lab tests four research sleeves out of sample with a strict one-day lag and volatility-scaled costs. Head over to Strategy Lab to explore the full net versus gross charts and stress tests — purely as research, never a live trading system.",
        quote: "",
        source_url: "",
        sources: ["Strategy Lab out-of-sample backtest"],
        receipts: ["OOS net beside gross", "research only"],
        card: null,
        strip: makeStrip("EURUSD", slots.catalog.byCode),
        followups: [
          "How does volatility-based sizing protect drawdowns?",
          "How is the live ledger doing?",
        ],
        refused: false,
        disclosure: DISCLAIMER,
        next_state: nextState(prevState, { lastIntent: "strategy_lab_backtest", lastTopic: "strategy_lab" }),
      };
    }

    var blend = testMap.BLEND || rows[0];
    var bNet = blend.net || {};
    var bGross = blend.gross || {};

    var written =
      "In the frozen 2019+ out-of-sample research backtest (strict t+1 execution lag, volatility-scaled transaction costs), the headline BLEND sleeve delivered an OOS net Sharpe of " +
      Number(bNet.sharpe || 0).toFixed(2) +
      " (gross " +
      Number(bGross.sharpe || 0).toFixed(2) +
      "), net CAGR of " +
      fmtPct(bNet.cagr || 0, 1) +
      " (gross " +
      fmtPct(bGross.cagr || 0, 1) +
      "), and max drawdown of " +
      fmtPct(bNet.max_drawdown || 0, 1) +
      " after " +
      fmtPct(bNet.cost_drag || 0, 2) +
      " annualised cost drag.\n\n" +
      "Full net-beside-gross sleeve comparison sits below. These figures are frozen research benchmarks — nothing in FX Regime Radar is a live trading system.";

    var speech =
      "Here's how the frozen out-of-sample test looks from 2019 onward: the blended sleeve posted a net Sharpe of " +
      Number(bNet.sharpe || 0).toFixed(2) +
      " beside a gross Sharpe of " +
      Number(bGross.sharpe || 0).toFixed(2) +
      ", with a max drawdown of " +
      Math.abs(Math.round((bNet.max_drawdown || 0) * 100)) +
      " percent after transaction costs. Remember, it's strictly a frozen research benchmark, not a live trading system.";

    return {
      intent: "strategy_lab_backtest",
      verdict: "✓ Strategy Lab · OOS net vs gross",
      subline: "frozen 2019+ test · strict t+1 lag · research benchmark only",
      written: written,
      speech: toSpeechText(speech, 3),
      quote: "",
      source_url: "",
      sources: ["Strategy Lab frozen OOS metrics (2019+)"],
      receipts: ["OOS net beside gross", "t+1 lag enforced", "not a live trading system"],
      card: { type: "strategy_lab", data: { rows: rows, note: sh.note || "" } },
      strip: makeStrip("EURUSD", slots.catalog.byCode),
      followups: [
        "How does volatility-based sizing protect drawdowns?",
        "How is the live ledger doing?",
        "Show me the SNB 2015 storm replay",
      ],
      refused: false,
      disclosure: DISCLAIMER,
      next_state: nextState(prevState, { lastIntent: "strategy_lab_backtest", lastTopic: "strategy_lab" }),
    };
  }

  /**
   * Render live hash-chained forecast ledger & frozen test proof.
   */
  function buildLedgerProofResponse(slots, askData, prevState) {
    var led = (askData && askData.ledger) || {};
    var liveBrier =
      led.live_brier !== null && led.live_brier !== undefined ? Number(led.live_brier).toFixed(3) : "pending";
    var frozenBrier =
      led.frozen_brier !== null && led.frozen_brier !== undefined ? Number(led.frozen_brier).toFixed(3) : "—";
    var prAuc =
      led.frozen_pr_auc !== null && led.frozen_pr_auc !== undefined ? Number(led.frozen_pr_auc).toFixed(3) : "—";
    var covLive = led.coverage_live ? (Number(led.coverage_live) * 100).toFixed(1) + "%" : "—";
    var covFrozen = led.coverage_frozen ? (Number(led.coverage_frozen) * 100).toFixed(1) + "%" : "—";

    var written =
      "The live forward-test ledger has been recording SHA-256 hash-chained forecasts for " +
      (led.days_live || 0) +
      " weekdays since " +
      (led.since || "launch") +
      " (" +
      (led.n_forecasts || 0) +
      " forecasts sealed before outcomes existed, " +
      (led.n_resolved || 0) +
      " resolved).\n\n" +
      "Live Brier score stands at " +
      liveBrier +
      " alongside the frozen 2019+ test Brier of " +
      frozenBrier +
      " and frozen PR-AUC of " +
      prAuc +
      " (vs 0.162 base rate). Conformal 90% interval coverage is " +
      covLive +
      " live (" +
      covFrozen +
      " frozen test), and chain head " +
      (led.chain_head_short || "—") +
      " is " +
      (led.chain_ok ? "independently verified" : "recorded") +
      ".";

    var speech =
      "Here's where the live forward-test ledger stands: it's on day " +
      (led.days_live || 0) +
      ", with " +
      (led.n_forecasts || 0) +
      " forecasts sealed and " +
      (led.n_resolved || 0) +
      " resolved. Live Brier sits at " +
      liveBrier +
      " compared with " +
      frozenBrier +
      " on the frozen test set, and 90 percent conformal coverage is holding at " +
      covLive +
      ". It's SHA-256 hash-chained so anyone can verify the record independently.";

    return {
      intent: "ledger_proof",
      verdict: "✓ Live forward-test ledger (" + (led.days_live || 0) + " days)",
      subline: "SHA-256 hash-chained · chain head " + (led.chain_head_short || "—"),
      written: written,
      speech: toSpeechText(speech, 3),
      quote: "",
      source_url: "",
      sources: ["the sealed forecast ledger", "conformal coverage record"],
      receipts: [
        "day " + (led.days_live || 0),
        (led.n_resolved || 0) + " resolved",
        "head " + (led.chain_head_short || "—"),
      ],
      card: {
        type: "ledger",
        data: {
          days_live: led.days_live || 0,
          since: led.since || "",
          n_forecasts: led.n_forecasts || 0,
          n_resolved: led.n_resolved || 0,
          live_brier: liveBrier,
          frozen_brier: frozenBrier,
          frozen_pr_auc: prAuc,
          coverage_live: covLive,
          coverage_frozen: covFrozen,
          chain_head_short: led.chain_head_short || "—",
          chain_ok: !!led.chain_ok,
        },
      },
      strip: makeStrip("EURUSD", slots.catalog.byCode),
      followups: [
        "How does the HMM work?",
        "Explain the Strategy Lab backtest results",
        "Give me today's market summary",
      ],
      refused: false,
      disclosure: DISCLAIMER,
      next_state: nextState(prevState, { lastIntent: "ledger_proof", lastTopic: "ledger_proof" }),
    };
  }

  /**
   * Render latest weekly Monday weather report summary.
   */
  function buildWeeklyResponse(slots, askData, prevState) {
    var wk = (askData && askData.weekly_latest) || null;
    if (wk && (wk.summary || wk.title)) {
      var written =
        "Latest Monday FX weather report (week of " +
        (wk.date || "recent") +
        "): " +
        (wk.title ? wk.title + ".\n\n" : "") +
        (wk.summary || "Open the Weekly page for the complete regime table, treasury lights, and live-ledger recap.");
      var speech =
        "The latest weekly weather report is from " +
        (wk.date || "this Monday") +
        ". " +
        (wk.summary || wk.title || "It summarises each major pair's regime, treasury light, and live ledger status.") +
        " You can open the full report on the Weekly page.";
      return {
        intent: "weekly_report",
        verdict: "✓ Weekly FX weather report · " + (wk.date || "latest"),
        subline: "published Monday snapshot · template-grounded",
        written: written,
        speech: toSpeechText(speech, 3),
        quote: "",
        source_url: "",
        sources: ["weekly FX weather report (" + (wk.date || "latest") + ")"],
        receipts: ["week of " + (wk.date || "latest"), "deterministic report"],
        card: { type: "weekly", data: wk },
        strip: makeStrip("EURUSD", slots.catalog.byCode),
        followups: [
          "Give me today's market summary",
          "Should I hedge €500k EUR/USD over 4 weeks?",
          "How is the live ledger doing?",
        ],
        refused: false,
        disclosure: DISCLAIMER,
        next_state: nextState(prevState, { lastIntent: "weekly_report", lastTopic: "weekly" }),
      };
    }
    return buildDailySummary(slots, askData, prevState);
  }

  /**
   * Honestly decline live readings for uncovered assets (never silently
   * substituting EUR/USD!).
   */
  function buildUncoveredDecline(slots, askData, prevState) {
    var first = slots.uncovered[0];
    var isEurChf = first.name === "EUR/CHF";
    var written = isEurChf
      ? "EUR/CHF isn't one of the 23 modelled regime pairs on the radar — we publish separate filtered regimes for EUR/USD and USD/CHF (plus the published EUR/CHF reference rate inside the Treasury calculator for CHF conversion).\n\nIf you'd like, I can read today's EUR/USD and USD/CHF regimes side by side or build a CHF-converted hedging plan on either leg."
      : first.name +
        " isn't among the 23 markets scored live on FX Regime Radar, and I never invent readings for assets outside today's published snapshot.\n\nThe radar publishes daily causal regimes across 3 FX majors, 10 G10 pairs, 5 emerging-market FX pairs, and 5 crypto majors (Bitcoin, Ethereum, XRP, BNB, and Cardano). Ask about any of those 23 markets, or ask a general portfolio risk or hedging concept question.";

    var speech = isEurChf
      ? "Euro-Swiss isn't one of our 23 directly modelled pairs, though we do track euro-dollar and dollar-Swiss separately and use the euro-Swiss rate for franc conversions. Would you like a side-by-side look at euro-dollar and dollar-Swiss instead?"
      : first.name +
        " isn't in the 23 markets we score live today, and I won't guess readings I don't have. We cover FX majors, G10 crosses, five emerging-market pairs, and five crypto majors including Bitcoin and Ethereum — happy to check any of those or walk through a portfolio risk concept.";

    return {
      intent: "uncovered_market_honest_decline",
      verdict: "— Not tracked live · " + first.name,
      subline: "23 FX & crypto markets covered · zero fabricated readings",
      written: written,
      speech: toSpeechText(speech, 3),
      quote: "",
      source_url: "",
      sources: ["coverage scope (23 tracked markets)"],
      receipts: ["23 covered markets", "zero invented readings"],
      card: null,
      strip: makeStrip(isEurChf ? "USDCHF" : "EURUSD", slots.catalog.byCode),
      followups: isEurChf
        ? [
            "Compare EUR/USD vs USD/CHF",
            "I have CHF 250,000 exposed to EUR, build a conservative plan",
            "What did the SNB say this month?",
          ]
        : [
            "Give me today's market summary",
            "How should I allocate risk across FX and crypto right now?",
            "What markets do you cover?",
          ],
      refused: false,
      disclosure: DISCLAIMER,
      next_state: nextState(prevState, { lastIntent: "uncovered_market_honest_decline", lastTopic: first.name }),
    };
  }

  /**
   * Plain-language follow-up simplification (`"Explain that simply"`, `"Why?"`).
   */
  function buildSimplifyFollowup(slots, askData, prevState) {
    var topic = prevState.lastTopic || prevState.lastIntent || "daily_summary";
    var pair = prevState.lastPair || "EURUSD";
    var m = slots.catalog.byCode[pair] || slots.catalog.byCode.EURUSD || {};

    var plainMap = {
      hedging_decision_plan: {
        written:
          "In plain words: hedging is currency insurance, not a bet on direction. The radar checks today's market weather for " +
          (m.label || pair) +
          ", sets a sensible share of your exposure to lock in now based on your comfort with swings, and shows the worst-case tail cost (Expected Shortfall) on the piece you leave open — so you know the exact trade-off before deciding.",
        speech:
          "Put simply, hedging is currency insurance, not a bet on which way rates move. We check today's market weather, suggest how much of your exposure to lock in across weekly slices, and quote the worst-case tail cost on whatever you leave open.",
      },
      portfolio_allocation_sizing: {
        written:
          "In plain words: instead of putting equal money into quiet currencies and jumpy crypto assets, risk budgeting sizes each holding by how wildly it moves and how steady its current regime looks. Calm markets earn a full normal risk budget; choppy or unusual markets are automatically dialed back so no single asset dominates your drawdowns.",
        speech:
          "Put simply, risk budgeting sizes each market by how bumpy it actually is. Quiet markets get a normal allocation, while jumpy or stressed markets are dialed back automatically so one volatile sleeve can't overwhelm your whole portfolio.",
      },
      ledger_proof: {
        written:
          "In plain words: every weekday we seal today's risk numbers with a cryptographic fingerprint before the next five days happen. A week later, we grade those sealed forecasts against what actually occurred — so nobody can cherry-pick history or edit past misses.",
        speech:
          "Put simply, every weekday we lock in our risk forecast with a digital fingerprint before the market moves. Five trading days later, we grade it against reality so the track record can never be edited after the fact.",
      },
      market_snapshot: {
        written:
          "In plain words: " +
          (m.label || pair) +
          " is currently in " +
          (m.regime || "calm") +
          " weather. Change risk (" +
          Math.round((m.change_risk_5d || 0) * 100) +
          "%) is the estimated chance that this weather shifts within five trading days, and the siren (" +
          Math.round(m.anomaly_pct || 0) +
          " of 100) measures how unusual today looks compared with calm history.",
        speech:
          "Put simply, " +
          spokenPair(pair, m.label) +
          " is in " +
          (m.regime || "calm") +
          " weather right now. The change risk tells you how likely that weather is to shift over the next five trading days, and the siren scores how strange today looks compared with quiet history.",
      },
    };

    var chosen = plainMap[topic] || {
      written:
        "In plain words: think of FX Regime Radar as a daily weather station for 23 FX and crypto markets. It never tries to guess which way prices will go — instead, it tells you whether conditions are calm, trending, choppy, or in crisis, how likely that weather is to shift this week, and how to size hedges or risk budgets calmly around those numbers.",
      speech:
        "Put simply, think of this radar as a daily weather station for currency and crypto markets. Rather than guessing price direction, it tells you how calm or stormy conditions are today and helps you size hedges and risk budgets thoughtfully around that weather.",
    };

    return {
      intent: "simplify_followup",
      verdict: "✓ Plain-language breakdown",
      subline: "jargon-free recap · continuing your session",
      written: chosen.written,
      speech: toSpeechText(chosen.speech, 3),
      quote: "",
      source_url: "",
      sources: ["plain-language explanation"],
      receipts: ["session context preserved"],
      card: null,
      strip: makeStrip(pair, slots.catalog.byCode),
      followups: [
        "Should I hedge €500k " + (m.label || "EUR/USD") + " over 4 weeks?",
        "How should I allocate risk across FX and crypto right now?",
        "Give me today's market summary",
      ],
      refused: false,
      disclosure: DISCLAIMER,
      next_state: nextState(prevState, {
        lastIntent: prevState.lastIntent || "simplify_followup",
      }),
    };
  }

  /**
   * Render a warm greeting / capability overview (`greeting_help`).
   */
  function buildGreetingResponse(slots, askData, prevState) {
    var total = slots.catalog.list.length || 23;
    var isThanks = /\b(thanks|thank\s+you|thx|merci|danke|helpful|appreciate)\b/i.test(slots.raw);
    if (isThanks) {
      return {
        intent: "greeting_help",
        verdict: "✓ Happy to help",
        subline: "ready for your next question",
        written:
          "Glad that helped. Feel free to tweak your amount, horizon, or risk tolerance, compare another market pair, check an official central-bank statement, or explore any risk concept whenever you're ready.",
        speech:
          "You're very welcome. Whenever you're ready, we can adjust a hedging plan, check another market, or walk through a risk concept.",
        quote: "",
        source_url: "",
        sources: [],
        receipts: [],
        card: null,
        strip: makeStrip(prevState.lastPair || "EURUSD", slots.catalog.byCode),
        followups: [
          "Give me today's market summary",
          "Should I hedge €500k EUR/USD over 4 weeks?",
          "How should I allocate risk across FX and crypto right now?",
        ],
        refused: false,
        disclosure: DISCLAIMER,
        next_state: nextState(prevState, { lastIntent: "greeting_help" }),
      };
    }

    var written =
      "Hello — I'm FX Regime Radar's conversational assistant, grounded in today's published risk data (" +
      (askData.data_through || "latest") +
      ") across " +
      total +
      " FX and crypto markets.\n\n" +
      "You can ask me to build a structured FX hedging ladder with your own amount, horizon, and risk tolerance; size a risk-budgeted allocation across FX and crypto; compare pairs; pull verbatim SNB, ECB, Fed, BoE, or BIS statements with SHA-256 receipts; replay historical storms; or explain finance concepts like Expected Shortfall, collars, carry trades, and volatility-based sizing.";

    var speech =
      "Hello — I'm FX Regime Radar's AI presenter, grounded in today's published numbers across " +
      total +
      " currency and crypto markets. Ask me for today's weather summary, a tailored hedging ladder with your own exposure amount, a risk-budgeted allocation, or an official central-bank statement.";

    return {
      intent: "greeting_help",
      verdict: "✓ Welcome to FX Regime Radar Q&A",
      subline: total + " markets · hedging plans · CB receipts · finance knowledge base",
      written: written,
      speech: toSpeechText(speech, 3),
      quote: "",
      source_url: "",
      sources: ["today's published state (" + (askData.data_through || "today") + ")"],
      receipts: [total + " markets", "multi-turn memory"],
      card: null,
      strip: makeStrip("EURUSD", slots.catalog.byCode),
      followups: [
        "Give me today's market summary",
        "Should I hedge €500k EUR/USD over 4 weeks?",
        "How should I allocate risk across FX and crypto right now?",
      ],
      refused: false,
      disclosure: DISCLAIMER,
      next_state: nextState(prevState, { lastIntent: "greeting_help", lastTopic: "help" }),
    };
  }

  /**
   * Render a matched Knowledge Base / FAQ response.
   */
  function buildKnowledgeResponse(hit, slots, askData, prevState) {
    var item = hit.item;
    var written = item.written || item.answer || "";
    var speech = item.spoken ? toSpeechText(item.spoken, 4) : toSpeechText(written, 3);
    var followups =
      Array.isArray(item.followups) && item.followups.length
        ? item.followups.slice(0, 3)
        : [
            "Explain that simply",
            "Should I hedge €500k EUR/USD over 4 weeks?",
            "Give me today's market summary",
          ];

    return {
      intent: "knowledge_base_search",
      verdict: "✓ " + (item.title || "Knowledge note"),
      subline: (item.category || "Finance & methodology") + " · curated knowledge base",
      written: written,
      speech: speech,
      quote: "",
      source_url: "",
      sources: [item.category ? item.category + " knowledge note" : "methodology & finance notes"],
      receipts: [item.category || "knowledge base", "educational · deterministic"],
      card: null,
      strip: makeStrip(slots.activePair || prevState.lastPair || "EURUSD", slots.catalog.byCode),
      followups: followups,
      refused: false,
      disclosure: DISCLAIMER,
      next_state: nextState(prevState, {
        lastIntent: "knowledge_base_search",
        lastTopic: item.id || item.title || "knowledge",
      }),
    };
  }

  /**
   * Warm, crash-proof open fallback for empty, gibberish, or unrecognised input.
   */
  function buildOpenFallback(slots, askData, prevState) {
    var total = slots.catalog.list.length || 23;
    var written =
      "I didn't recognize a specific market, risk concept, or central bank in that message — no problem, here's how I can help right away.\n\n" +
      "Try asking for a hedging plan (\"Should I hedge €500k EUR/USD over 4 weeks?\"), a portfolio risk allocation (\"How should I allocate risk across FX and crypto right now?\"), a live reading on any of our " +
      total +
      " tracked markets, an official central-bank statement (SNB, ECB, Fed, BoE, BIS), or a risk concept like Expected Shortfall, FX collars, carry trades, or our Hidden Markov Model.";

    var speech =
      "I didn't quite catch a specific market or finance topic there, though I'm ready to help. Try asking for today's market summary, a hedging plan with your exposure amount, a risk allocation across FX and crypto, or an explanation of a risk concept.";

    return {
      intent: "open_fallback",
      verdict: "? Let's narrow that down",
      subline: "pick a suggestion below or ask about any market, hedge plan, or concept",
      written: written,
      speech: toSpeechText(speech, 3),
      quote: "",
      source_url: "",
      sources: [],
      receipts: [total + " covered markets"],
      card: null,
      strip: makeStrip(prevState.lastPair || "EURUSD", slots.catalog.byCode),
      followups: [
        "Give me today's market summary",
        "Should I hedge €500k EUR/USD over 4 weeks?",
        "What is Expected Shortfall vs VaR?",
      ],
      refused: false,
      disclosure: DISCLAIMER,
      next_state: nextState(prevState, { lastIntent: "open_fallback" }),
    };
  }

  // =========================================================================
  // 6. MAIN DISPATCHER (`answer`)
  // =========================================================================

  /**
   * Route a user question through the 18-intent conversational NLU pipeline,
   * preserving multi-turn dialogue state and producing dual `written` + `speech`
   * outputs, structured visual cards, receipts, and contextual follow-up chips.
   *
   * @param {string} question - Raw user text or voice transcript.
   * @param {Object} askData - Loaded `public/data/ask.json` bundle.
   * @param {?Object} [state] - Previous turn's dialogue state (`createState()`).
   * @param {?{mode?: "written"|"speech", includeDecision?: boolean}} [options]
   * @returns {Object} Unified conversational reply payload.
   */
  function answer(question, askData, state, options) {
    var data = askData && typeof askData === "object" ? askData : {};
    var prev = state && typeof state === "object" ? state : createState();
    var opts = options && typeof options === "object" ? options : {};
    var cleanQ = String(question || "").trim().slice(0, 600);

    if (!cleanQ || /<\/?(?:script|img|svg|iframe|object|embed|style|link)\b/i.test(cleanQ)) {
      return buildOpenFallback(parseSlots("", data, prev), data, prev);
    }

    var slots = parseSlots(cleanQ, data, prev);
    var q = slots.raw;
    var low = slots.low;

    // 1. Greeting / small talk / help
    if (GREETING_RE.test(q)) {
      return buildGreetingResponse(slots, data, prev);
    }

    // 2. Plain-language follow-up ("Explain that simply", "Why?")
    if (SIMPLIFY_RE.test(q) && !slots.pairs.length && !slots.institution) {
      return buildSimplifyFollowup(slots, data, prev);
    }

    // 3. Multi-turn slot carry-over & explicit tolerance/horizon/amount mutations
    var isExplicitSlotMutation =
      /\b(switch\s+to|change\s+(?:it\s+)?to|make\s+it|set\s+(?:it\s+)?to|try)\b/i.test(q) &&
      (slots.tolerance !== null || slots.horizonWeeks !== null || slots.amount !== null) &&
      (!!prev.lastPair || prev.lastAmount !== null);

    if (
      (slots.isFollowup &&
        (prev.lastIntent === "hedging_decision_plan" || prev.lastIntent === "portfolio_allocation_sizing") &&
        !PURE_DIRECTION_RE.test(q) &&
        !BUY_SELL_RE.test(q)) ||
      isExplicitSlotMutation
    ) {
      if (prev.lastIntent === "portfolio_allocation_sizing" && slots.pairs.length === 0) {
        return buildPortfolioResponse(slots, data, prev);
      }
      return buildHedgingResponse(slots, data, prev, opts);
    }

    // 4. Pure price-direction forecast refusal (constitutional Rule 5)
    //    Exempt educational "why do you refuse" / "how does" questions.
    var isMethodologyMeta = /\b(why\s+do\s+you\s+refuse|how\s+(?:do|does)\s+(?:you|the\s+radar|the\s+hmm|xgboost|volatility))\b/i.test(
      q
    );
    if (!isMethodologyMeta && PURE_DIRECTION_RE.test(q)) {
      return buildDirectionRefusal(slots, data, prev);
    }

    // 4b. Uncovered markets & crosses MUST be declined honestly BEFORE hedging (never silently substitute EUR/USD!)
    if (slots.uncovered.length > 0 && slots.pairs.length === 0 && !EQUITY_BOND_GENERAL_RE.test(q)) {
      return buildUncoveredDecline(slots, data, prev);
    }

    // 5. Hedging decision plan (exposure, hedge, tranche, ladder, amount + pair, treasury light)
    if (
      HEDGING_INTENT_RE.test(q) ||
      (slots.amount !== null && (slots.pairs.length > 0 || slots.tolerance !== null || slots.horizonWeeks !== null) && !PORTFOLIO_INTENT_RE.test(q))
    ) {
      // Route purely conceptual hedging questions ("How does tranche laddering work?", "What is Expected Shortfall vs VaR?", "How do FX forwards compare to collars?") to KB!
      if (
        /\b(what\s+(?:is|are)|explain|how\s+(?:do|does)|why\s+(?:do|does)|compare\s+to\s+collars?|forwards?\s+vs|forwards?\s+compare|difference\s+between)\b/i.test(
          q
        ) &&
        !slots.pairs.length &&
        slots.amount === null &&
        !slots.tolerance &&
        !slots.horizonWeeks &&
        !/\btreasury\s+light\b/i.test(q)
      ) {
        var kbHedge = searchKnowledgeBase(q, data);
        if (kbHedge) return buildKnowledgeResponse(kbHedge, slots, data, prev);
      }
      return buildHedgingResponse(slots, data, prev, opts);
    }

    // 6. Portfolio allocation, risk budgeting, position sizing, & general investing questions
    if (PORTFOLIO_INTENT_RE.test(q)) {
      // Conceptual educational question without live-allocation cue? Check KB first when purely definitional.
      if (
        /^(?:what\s+(?:is|are)|how\s+(?:do|does)|explain|why\s+(?:do|does|are))\b/i.test(q) &&
        slots.amount === null &&
        !/\b(right\s+now|today|allocate\s+risk|my\s+portfolio|across\s+fx)\b/i.test(q)
      ) {
        var kbPort = searchKnowledgeBase(q, data);
        if (kbPort) return buildKnowledgeResponse(kbPort, slots, data, prev);
      }
      return buildPortfolioResponse(slots, data, prev);
    }

    // 7. Explicit buy/sell directive question → constructive reframe + deterministic decision panel
    if (!isMethodologyMeta && BUY_SELL_RE.test(q)) {
      // If specifically asking about uncovered asset + buy/sell ("Should I buy gold/stocks?")
      if (slots.uncovered.length && !slots.pairs.length && EQUITY_BOND_GENERAL_RE.test(q)) {
        return buildPortfolioResponse(slots, data, prev);
      }
      return buildBuySellReframe(slots, data, prev, opts);
    }

    // 8. Historical storm replays (SNB 2015, COVID 2020, Credit Suisse 2023) — MUST precede CB statements so "SNB 2015 unpegging" never hijacks into current SNB receipt!
    if (STORM_RE.test(q)) {
      return buildStormsResponse(slots, data, prev);
    }

    // 9. Official central-bank statement with receipt (before calendar when doc verb or "say/said/announce/statement" present)
    if (slots.institution && DOC_VERB_RE.test(q) && !/\b(when\s+is\s+the\s+next|next\s+meeting|upcoming)\b/i.test(q)) {
      return buildOfficialReceiptResponse(slots, data, prev);
    }

    // 10. Scheduled macro / central-bank calendar
    if (CALENDAR_RE.test(q)) {
      return buildCalendarResponse(slots, data, prev);
    }

    // 11. Official CB fallback if institution is named without calendar cues
    if (slots.institution && !slots.pairs.length) {
      return buildOfficialReceiptResponse(slots, data, prev);
    }

    // 11b. Conceptual KB questions mentioning example currencies ("What are safe-haven currencies like CHF and JPY?") without live/today/comparison cues
    var isConceptualDef =
      /^(?:what\s+(?:is|are)|why\s+(?:is|are|do|does)|how\s+(?:do|does)|explain\b)/i.test(q) &&
      !COMPARE_RE.test(q) &&
      !/\b(today|right\s+now|currently|current|regime\s+for|change\s+risk|siren\s+for|latest)\b/i.test(q);
    if (isConceptualDef) {
      var kbDef = searchKnowledgeBase(q, data);
      if (kbDef && kbDef.score >= 3.5) {
        return buildKnowledgeResponse(kbDef, slots, data, prev);
      }
    }

    // 12. Compare two or more markets
    if (COMPARE_RE.test(q) && (slots.pairs.length >= 2 || (slots.pairs.length === 1 && prev.lastPair))) {
      return buildComparisonResponse(slots, data, prev);
    }

    // 13. Strategy Lab OOS backtests
    if (STRATEGY_RE.test(q)) {
      return buildStrategyLabResponse(slots, data, prev);
    }

    // 14. Live forward-test ledger / SHA-256 proof / Brier / coverage
    if (LEDGER_RE.test(q)) {
      return buildLedgerProofResponse(slots, data, prev);
    }

    // 15. Weekly weather report
    if (WEEKLY_RE.test(q)) {
      return buildWeeklyResponse(slots, data, prev);
    }

    // 16. Regime filter ("Which markets are calm?") or market ranking ("riskiest / steadiest")
    if (
      RANKING_RE.test(q) ||
      (slots.regimeFilter && /\b(which|what|how\s+many|list|show)\b/i.test(low) && !slots.pairs.length)
    ) {
      return buildRegimeOrRankingResponse(slots, data, prev);
    }

    // 17. Uncovered market honest decline (ONLY if no covered pair was named and not general education)
    if (slots.uncovered.length && !slots.pairs.length) {
      if (EQUITY_BOND_GENERAL_RE.test(q) && /\b(invest|diversif|portfolio|risk|hedge)\b/i.test(q)) {
        return buildPortfolioResponse(slots, data, prev);
      }
      return buildUncoveredDecline(slots, data, prev);
    }

    // 18. Named covered market snapshot (single pair live reading)
    if (slots.pairs.length >= 1) {
      return buildMarketSnapshot(slots, data, prev);
    }

    // 19. Daily market summary across all 23 markets
    if (SUMMARY_RE.test(q)) {
      return buildDailySummary(slots, data, prev);
    }

    // 20. Curated Knowledge Base + Methodology FAQ search (weighted phrase + TF-IDF)
    var kbHit = searchKnowledgeBase(q, data);
    if (kbHit) {
      return buildKnowledgeResponse(kbHit, slots, data, prev);
    }

    // 21. General equity/bond/investment fallback if user mentions asset classes broadly
    if (EQUITY_BOND_GENERAL_RE.test(q)) {
      return buildPortfolioResponse(slots, data, prev);
    }

    // 22. Warm, crash-proof open fallback
    return buildOpenFallback(slots, data, prev);
  }

  // =========================================================================
  // 7. PUBLIC MODULE EXPORT (`window.FXRadarQA` & CommonJS)
  // =========================================================================

  var FXRadarQA = {
    version: ENGINE_VERSION,
    DISCLAIMER: DISCLAIMER,
    createState: createState,
    parseSlots: parseSlots,
    answer: answer,
    toSpeechText: toSpeechText,
    computeHedgingPlan: computeHedgingPlan,
    computePortfolioSizing: computePortfolioSizing,
    searchKnowledgeBase: searchKnowledgeBase,
    buildMarketCatalog: buildMarketCatalog,
    formatMoney: formatMoney,
    formatMoneySpoken: formatMoneySpoken,
    spokenPair: spokenPair,
  };

  if (typeof module !== "undefined" && module.exports) {
    module.exports = FXRadarQA;
  }
  if (root && typeof root === "object") {
    root.FXRadarQA = FXRadarQA;
  }
})(typeof window !== "undefined" ? window : typeof globalThis !== "undefined" ? globalThis : this);
