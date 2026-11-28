from datetime import date
from pathlib import Path
import pandas as pd


def export_to_obsidian(words: list[dict], vault_subfolder: str) -> Path:
    target_dir = Path(vault_subfolder).expanduser()
    target_dir.mkdir(parents=True, exist_ok=True)

    today_str = date.today().isoformat()
    file_path = target_dir / f"8sidor-{today_str}.md"

    lines = [
        f"# Svenska glosor – 8 Sidor ({today_str})",
        "",
        f"Antal sparade ord: **{len(words)}**",
        "",
        "| Grundform | Betydelse | Ordklass | Böjd form | Exempelmening | Källa |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |",
    ]

    for w in words:
        lemma = w.get("lemma", "")
        meaning = w.get("meaning", "").replace("|", "\\|")
        pos = w.get("pos", "")
        surface = w.get("surface_form", "")
        sentence = w.get("context_sentence", "").replace("|", "\\|")
        url = w.get("source_url", "")
        source_link = f"[Artikel]({url})" if url else "-"
        lines.append(f"| **{lemma}** | {meaning} | {pos} | {surface} | {sentence} | {source_link} |")

    lines.append("")
    file_path.write_text("\n".join(lines), encoding="utf-8")
    return file_path


def export_to_csv_bytes(words: list[dict]) -> bytes:
    df = pd.DataFrame(words)
    cols = [
        c
        for c in ["lemma", "meaning", "pos", "surface_form", "context_sentence", "source_url"]
        if c in df.columns
    ]
    return df[cols].to_csv(index=False).encode("utf-8")