"""Answer kaggle_llm/prompts.json with an Ollama (this PC's, or the one on Kaggle), in the notebook's format.

Two uses: check the scoring chain end to end without Kaggle, and give the 9B's
answers on this PC to compare with the 9B's answers on Kaggle -- the same
questions and settings must give the same answers, or the comparison is not fair.

    python scripts/run_prompts_local.py                    # qwen3.5:9b
    python scripts/run_prompts_local.py --model qwen3.5:9b --out kaggle_llm/results
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import backend  # noqa: E402,F401 - reads .env: REASONER_URL / REASONER_API_KEY
from src.cv_pipeline.reasoner import auth_headers  # noqa: E402


def chat(url: str, model: str, prompt: dict, options: dict):
    from src.cv_pipeline import llm_http
    if llm_http.is_openai(url):                       # a hosted model: Nemotron on NVIDIA, OpenRouter...
        started = time.time()
        message = llm_http.chat(url, model, [{"role": "system", "content": prompt["system"]},
                                             {"role": "user", "content": prompt["user"]}],
                                schema=prompt.get("format"), max_tokens=options["num_predict"], think=False)
        return {"message": message, "eval_count": None}, time.time() - started
    body = {"model": model, "stream": False, "think": False,
            "messages": [{"role": "system", "content": prompt["system"]},
                         {"role": "user", "content": prompt["user"]}],
            "options": options}
    if prompt.get("format"):
        body["format"] = prompt["format"]
    request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json", **auth_headers()})
    started = time.time()
    with urllib.request.urlopen(request, timeout=1800) as response:
        data = json.loads(response.read())
    return data, time.time() - started


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default=os.environ.get("REASONER_MODEL", "qwen3.5:9b"))
    parser.add_argument("--url", default=os.environ.get("REASONER_URL", "http://127.0.0.1:11434/api/chat"))
    parser.add_argument("--label", default=None, help="PC or Kaggle (default: from the address)")
    parser.add_argument("--prompts", default=str(ROOT / "kaggle_llm" / "prompts.json"))
    parser.add_argument("--out", default=str(ROOT / "kaggle_llm" / "results"))
    args = parser.parse_args()

    data = json.loads(Path(args.prompts).read_text(encoding="utf-8"))
    results = []
    for i, prompt in enumerate(data["prompts"]):
        reply, seconds = chat(args.url, args.model, prompt, data["options"])
        results.append({"id": prompt["id"], "content": reply["message"]["content"],
                        "seconds": round(seconds, 2), "tokens": reply.get("eval_count")})
        if i % 20 == 0:
            print(f"{i}/{len(data['prompts'])}", flush=True)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    from src.cv_pipeline.reasoner import is_remote
    from src.cv_pipeline.llm_http import is_openai
    label = args.label or ("API" if is_openai(args.url) else "Kaggle" if is_remote(args.url) else "PC")
    path = out / f"answers_{re.sub(r'[^a-z0-9]+', '_', args.model.lower())}_{label.lower()}.json"
    path.write_text(json.dumps({"model": args.model, "name": f"{args.model} ({label})",
                                "options": data["options"], "answers": results},
                               ensure_ascii=False), encoding="utf-8")
    print(f"{len(results)} answers -> {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
