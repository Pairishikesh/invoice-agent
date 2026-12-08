import argparse
import os
import sys
from pathlib import Path

from invoice_agent import config
from invoice_agent.money import fmt_inr


def _say(text: str) -> None:
    """Print, falling back to 'Rs' when the console cannot show the rupee sign (Windows cp1252)."""
    enc = sys.stdout.encoding or "ascii"
    try:
        text.encode(enc)
    except UnicodeEncodeError:
        text = text.replace("₹", "Rs ").replace("−", "-")
        text = text.encode(enc, "replace").decode(enc)
    print(text)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="invoice_agent", description="Invoice-to-procurement agent")
    ap.add_argument("data", type=Path, help="data folder (item_master.csv, purchase_orders.csv, ..., invoices/)")
    ap.add_argument("--out", type=Path, default=config.ROOT / "outputs")
    ap.add_argument("--ui", action="store_true", help="start the web app")
    ap.add_argument("--commit-payments", action="store_true", help="record paid bills in state/paid_register.csv")
    ap.add_argument("--no-haiku", "--no-second-reader", dest="no_second_reader", action="store_true")
    ap.add_argument("--gstin-check", choices=["official", "shape"], default="official")
    ap.add_argument("--port", type=int, default=8000)
    a = ap.parse_args(argv)
    config.GSTIN_MODE = a.gstin_check
    from invoice_agent.pipeline import DataError, run
    if a.ui:
        import uvicorn
        from invoice_agent.web.app import create_app
        try:  # one run first, so a bad data folder fails here and not on the first page load
            run(a.data, a.out, not a.no_second_reader, False)
        except DataError as ex:
            print(f"Error: {ex}", file=sys.stderr)
            return 2
        _say(f"Bill check is at http://127.0.0.1:{a.port} (Ctrl+C stops it)")
        uvicorn.run(create_app(a.data, a.out, not a.no_second_reader), host="127.0.0.1", port=a.port)
        return 0
    try:
        res = run(a.data, a.out, not a.no_second_reader, a.commit_payments)
    except DataError as ex:
        print(f"Error: {ex}", file=sys.stderr)
        return 2
    t = res.totals
    need = sum(1 for d in res.decisions if d.group == "needs_answer")
    why = {"off": " (--no-haiku)" if a.no_second_reader else
           ("" if os.environ.get("ANTHROPIC_API_KEY") else " (no ANTHROPIC_API_KEY)"),
           "failed": " (the model call failed; local reads used)", "on": ""}[res.second_reader]
    out = [f"Invoice agent: {len(res.decisions)} bills read from {a.data / 'invoices'}",
           f"  Pay now:          {fmt_inr(t['pay_now'])}",
           f"  Hold:             {fmt_inr(t['hold'])}",
           f"  Billed:           {fmt_inr(t['billed'])} (duplicate and paid-cash bills left out)",
           *([f"  Paid earlier:     {fmt_inr(t['paid_before'])} (in earlier committed runs)"] if t.get("paid_before") else []),
           f"  Need an answer:   {need} bill{'s' if need != 1 else ''} (see whatsapp_drafts.md)",
           f"  Review queue:     {res.review_count} items (review_queue.csv)",
           f"  Haiku read:       {res.second_reader}{why}"]
    if res.unreadable:
        out.append(f"  NOT READ:         {', '.join(n for n, _ in res.unreadable)} (see review_queue.csv)")
    out.append(f"  GSTIN check:      {config.GSTIN_MODE}")
    out.append(f"  Register:         {res.committed} payments recorded" if a.commit_payments
               else "  Register:         untouched (dry run; --commit-payments records payments)")
    out.append(f"Files are in {a.out}")
    _say("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
