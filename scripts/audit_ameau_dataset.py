from pathlib import Path

from app.ingestion.ameau_dataset import load_prepared_documents


def main() -> None:
    raw_dir = Path("data/raw/ameau01")
    documents, report = load_prepared_documents(raw_dir)
    print("Dataset preparation audit passed.")
    for name, value in report.items():
        print(f"{name}: {value}")
    print(f"sample_source_id: {documents[0].source_id if documents else '(none)'}")
    print(f"sample_content_characters: {len(documents[0].content) if documents else 0}")
    print("No ticket text or synthetic personal values are printed.")


if __name__ == "__main__":
    main()

