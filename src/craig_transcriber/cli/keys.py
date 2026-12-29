"""
`scribe keys` -- which Gemini keys in .env Google takes, for each model the site uses, and why it turns one away.

Usage:
    scribe keys --dry-run      # the keys and models it would try, and today's counts: no call
    scribe keys                # one tiny call for each key and model
    scribe keys --model gemini-flash-latest     # that model alone (may be repeated)

Google's free limits are for each model and each Google project, not each key: keys made in one project share
one limit, however many there are. The list at https://aistudio.google.com/apikey names each key's project.
"""

from __future__ import annotations

import argparse
import math
from pathlib import Path

from ..llm.gemini import DEFAULT_MODEL, is_quota_error
from ..llm.keys import KeyPool, api_keys, daily_quota, is_bad_key, key_name, require_keys, rest_for
from ..rag.config import DEFAULT_CONFIG, load_config


def try_key(pool: KeyPool, number: int, key: str) -> tuple[bool, str]:
    """(whether Google answers, what came of it)."""
    label = f"key {number}"
    pool.count_call(label)
    try:
        pool.make_client(key).models.generate_content(model=pool.model, contents="Answer with the word ok.")
    except Exception as exc:  # noqa: BLE001 -- the SDK raises many types, and each is an answer here
        if is_bad_key(exc):
            return False, f"NOT ACCEPTED: {str(exc)[:200]}"
        if is_quota_error(exc):
            pool.mark_exhausted(label, exc)
            if rest_for(exc) != math.inf:
                return False, "asked too fast: it works again in a minute"
            said = daily_quota(exc)
            return False, "out for today" + (f" (Google's limit: {said} a day for its project)" if said is not None else "")
        return False, f"error: {type(exc).__name__}: {str(exc)[:200]}"
    pool.works(label)
    return True, "works"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="scribe keys", description="Try every Gemini key in .env.",
                                     formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__.split("Usage:")[1])
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG, help="settings file (default config/rag.toml)")
    parser.add_argument("--model", action="append", help="only this model (repeatable)")
    parser.add_argument("--dry-run", action="store_true", help="say what it would try, without calling Google")
    args = parser.parse_args(argv)
    config, keys = load_config(args.config), require_keys()
    models = args.model or list(dict.fromkeys([*config.stories.models, DEFAULT_MODEL, config.llm.gemini.model]))
    print(f"{len(keys)} key(s), {len(models)} model(s): {len(keys) * len(models)} tiny call(s).")
    for model in models:
        pool = KeyPool(api_keys, config.llm.gemini.daily_limit, model)
        print(f"\n{model}")
        good = 0
        for number, key in pool.live():
            used = pool._usage().get(pool._slot(key), 0)
            ok, said = (False, "not tried") if args.dry_run else try_key(pool, number, key)
            good += ok
            print(f"  {key_name(key)}: {said} ({used} asked from here today)", flush=True)
        if not args.dry_run:
            print(f"  -> {good} of {len(keys)} answer now")
    if not args.dry_run:
        print("\nKeys of one Google project share its limit. Each key's project: https://aistudio.google.com/apikey")
