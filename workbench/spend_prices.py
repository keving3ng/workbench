from dataclasses import dataclass

ANTHROPIC_SOURCE = 'https://platform.claude.com/docs/en/about-claude/pricing'
OPENAI_SOURCE = 'https://developers.openai.com/api/docs/pricing'
PRICES_CHECKED_ON = '2026-12-27'
PRICED_FROM = '2026-01-01'
MILLION = 1_000_000
DATE_SUFFIX = 9
WEB_SEARCH_USD = 0.01
FAST_MULTIPLIER = 2

HAIKU_LONG_PROMPT = 100_000
OPENAI_LONG_PROMPT = 272_000
PROMPT_BAND_FLOORS = (HAIKU_LONG_PROMPT, OPENAI_LONG_PROMPT)


@dataclass(frozen=True)
class Rates:
    input: float
    cache_write_5m: float
    cache_write_1h: float
    cache_read: float
    output: float


@dataclass(frozen=True)
class Price:
    model: str
    effective_from: str
    source: str
    rates: Rates
    long_rates: Rates | None = None
    long_prompt_over: int | None = None


def anthropic(model: str, rates: Rates, long_rates: Rates | None = None) -> Price:
    over = None if long_rates is None else HAIKU_LONG_PROMPT
    return Price(model, PRICED_FROM, ANTHROPIC_SOURCE, rates, long_rates, over)


def openai(model: str, rates: Rates, long_rates: Rates) -> Price:
    return Price(model, PRICED_FROM, OPENAI_SOURCE, rates, long_rates, OPENAI_LONG_PROMPT)


PRICES = (
    anthropic('claude-fable-5-2', Rates(8, 10, 16, 0.2, 40)),
    anthropic('claude-fable-5-1', Rates(10, 12.5, 20, 0.25, 50)),
    anthropic('claude-fable-5', Rates(10, 12.5, 20, 1, 50)),
    anthropic('claude-opus-5-6', Rates(4, 5, 8, 0.2, 20)),
    anthropic('claude-opus-5-5', Rates(4, 5, 8, 0.2, 20)),
    anthropic('claude-opus-5', Rates(5, 6.25, 10, 0.5, 25)),
    anthropic('claude-opus-4-8', Rates(5, 6.25, 10, 0.5, 25)),
    anthropic('claude-opus-4-7', Rates(5, 6.25, 10, 0.5, 25)),
    anthropic('claude-opus-4-6', Rates(5, 6.25, 10, 0.5, 25)),
    anthropic('claude-opus-4-5', Rates(5, 6.25, 10, 0.5, 25)),
    anthropic('claude-sonnet-5-6', Rates(2, 2.5, 4, 0.1, 10)),
    anthropic('claude-sonnet-5-5', Rates(2, 2.5, 4, 0.1, 10)),
    anthropic('claude-sonnet-5', Rates(2, 2.5, 4, 0.2, 10)),
    anthropic('claude-sonnet-4-6', Rates(3, 3.75, 6, 0.3, 15)),
    anthropic('claude-sonnet-4-5', Rates(3, 3.75, 6, 0.3, 15)),
    anthropic('claude-haiku-5-5', Rates(0.1, 0.125, 0.2, 0.01, 0.5), Rates(0.5, 0.625, 1, 0.05, 2.5)),
    anthropic('claude-haiku-4-5', Rates(1, 1.25, 2, 0.1, 5)),
    openai('gpt-6.3-astra', Rates(8, 10, 20, 0.4, 40), Rates(16, 20, 40, 0.8, 60)),
    openai('gpt-6.2-sol', Rates(2, 2.5, 5, 0.1, 10), Rates(4, 5, 10, 0.2, 15)),
    openai('gpt-6-luna', Rates(0.1, 0.125, 0.25, 0.01, 0.5), Rates(0.2, 0.25, 0.5, 0.02, 0.75)),
)


def is_release_of(model: str, priced: str) -> bool:
    if model == priced:
        return True
    suffix = model.removeprefix(priced)
    if suffix == model:
        return False
    dated = len(suffix) >= DATE_SUFFIX and suffix.startswith('-') and suffix[1:DATE_SUFFIX].isdigit()
    return dated or suffix.startswith('[')


def price_for(model: str, day: str) -> Price | None:
    matches = [price for price in PRICES if is_release_of(model, price.model) and price.effective_from <= day]
    return max(matches, key=lambda price: price.effective_from, default=None)


def is_long(price: Price, prompt_band: int) -> bool:
    if price.long_prompt_over is None:
        return False
    return prompt_band > PROMPT_BAND_FLOORS.index(price.long_prompt_over)


def usd_for(row: dict) -> float | None:
    price = price_for(row['model'], row['day'])
    if price is None:
        return None
    rates = price.long_rates if price.long_rates and is_long(price, row['prompt_band']) else price.rates
    tokens = (
        row['input_tokens'] * rates.input
        + row['cache_write_5m_tokens'] * rates.cache_write_5m
        + row['cache_write_1h_tokens'] * rates.cache_write_1h
        + row['cache_read_tokens'] * rates.cache_read
        + row['output_tokens'] * rates.output
    )
    multiplier = FAST_MULTIPLIER if row['fast'] else 1
    return tokens * multiplier / MILLION + row['web_searches'] * WEB_SEARCH_USD


@dataclass(frozen=True)
class Subscription:
    name: str
    monthly_usd: float
    first_day: str
    last_day: str | None
    note: str


SUBSCRIPTIONS = (
    Subscription('Claude Max 20x', 200, '2026-07-01', '2026-12-26',
                 'Assumed unchanged back to July 2026; the plan tier is from the Claude app, not from a bill.'),
    Subscription('Claude Ultra', 200, '2026-12-27', None, 'Changed from Max on 27 Dec 2026.'),
    Subscription('ChatGPT Plus', 20, '2026-12-01', None,
                 'The Codex logs say Plus; the start date is assumed from the first Codex session.'),
)
