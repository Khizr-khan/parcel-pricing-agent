"""Test the agent from Command Prompt, without the UI.
Usage:  python run.py "Increase total revenue by 1% by adjusting OB/3P discounts only in the 6-10 lb break"
Starts from the starting contract every time. Uses your Groq key from .env.
"""
import os, sys
from dotenv import load_dotenv
import engine as E
import harness as H
from tools import Tools


def main():
    if len(sys.argv) < 2:
        print(__doc__); return
    load_dotenv()
    key = os.environ.get("GROQ_API_KEY")
    if not key:
        print("GROQ_API_KEY not found in .env"); return
    lines = []
    def log(s):
        print(s); lines.append(s)

    prep = E.load(os.path.dirname(os.path.abspath(__file__)))
    tools = Tools(prep, E.new_contract())
    answer, steps = H.run_turn(sys.argv[1], [], tools, H.Brain(key), log)
    log("\n=== ANSWER ===\n" + answer)
    p = tools.get_pnl()
    log(f"\n[check] total revenue {p['Total revenue (total $)']['current']:,.2f} -> "
        f"{p['Total revenue (total $)']['draft']:,.2f} ({p['total_revenue_change_pct']:+.2f}%)")
    print(f"log saved: {H.save_log(lines)}")


if __name__ == "__main__":
    main()
