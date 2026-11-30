from pathlib import Path
from datasets import load_dataset

out = Path("data/raw/hf"); out.mkdir(parents=True, exist_ok=True)
# Names are from memory: if one fails, search the Hub for the dataset and fix the id.
targets = {
    "fiqa": ("explodinggradients/fiqa", "ragas_eval"),
    "finance_alpaca": ("gbharti/finance-alpaca", None),
}
for name, (repo, cfg) in targets.items():
    try:
        ds = load_dataset(repo, cfg) if cfg else load_dataset(repo)
        for split in ds:
            p = out / f"{name}_{split}.jsonl"
            ds[split].to_json(str(p))
            print("saved", p, len(ds[split]))
    except Exception as e:
        print("SKIPPED", name, "->", repr(e)[:200])