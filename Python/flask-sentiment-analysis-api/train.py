"""Train the sentiment model in model/ on the IMDB movie reviews dataset."""

import random
import tarfile
import tempfile
import urllib.request
from pathlib import Path

import spacy
from spacy.training import Example
from spacy.util import compounding, fix_random_seed, minibatch

DATA_URL = "https://ai.stanford.edu/~amaas/data/sentiment/aclImdb_v1.tar.gz"
OUTPUT_DIR = Path("model")
N_TEXTS = 5000
N_ITER = 8
SEED = 0


def load_data(limit, split=0.8):
    """Download the IMDB training reviews and split them into train and dev."""
    archive = Path(tempfile.gettempdir()) / "aclImdb_v1.tar.gz"
    if not archive.exists():
        print("Downloading", DATA_URL)
        partial = archive.with_suffix(".part")
        urllib.request.urlretrieve(DATA_URL, partial)
        partial.rename(archive)

    # Read the reviews straight from the archive without extracting it
    reviews = []
    with tarfile.open(archive) as tar:
        for member in tar:
            parts = member.name.split("/")
            if len(parts) == 4 and parts[1] == "train" and parts[2] in ("pos", "neg"):
                text = tar.extractfile(member).read().decode("utf-8")
                reviews.append((member.name, text, parts[2] == "pos"))

    reviews.sort()
    random.shuffle(reviews)
    data = [(text, {"cats": {"POSITIVE": float(pos)}}) for _, text, pos in reviews[:limit]]
    split = int(len(data) * split)
    return data[:split], data[split:]


def evaluate(nlp, data):
    """Return the share of reviews classified correctly."""
    docs = nlp.pipe(text for text, _ in data)
    correct = sum(
        (doc.cats["POSITIVE"] >= 0.5) == (gold["cats"]["POSITIVE"] >= 0.5)
        for doc, (_, gold) in zip(docs, data)
    )
    return correct / len(data)


def main():
    fix_random_seed(SEED)

    nlp = spacy.blank("en")
    # textcat_multilabel allows a single label; textcat requires at least two
    textcat = nlp.add_pipe("textcat_multilabel")
    textcat.add_label("POSITIVE")

    print("Loading IMDB data...")
    train_data, dev_data = load_data(N_TEXTS)
    print(f"Using {len(train_data)} training and {len(dev_data)} evaluation examples")

    examples = [Example.from_dict(nlp.make_doc(text), gold) for text, gold in train_data]
    optimizer = nlp.initialize(lambda: examples)

    print("Training the model...")
    for i in range(N_ITER):
        random.shuffle(examples)
        losses = {}
        for batch in minibatch(examples, size=compounding(4.0, 32.0, 1.001)):
            nlp.update(batch, sgd=optimizer, drop=0.2, losses=losses)
        with nlp.use_params(optimizer.averages):
            accuracy = evaluate(nlp, dev_data)
        print(f"{i + 1:>2}  loss={losses['textcat_multilabel']:.3f}  accuracy={accuracy:.3f}")

    with nlp.use_params(optimizer.averages):
        nlp.to_disk(OUTPUT_DIR)
    print("Saved model to directory:", OUTPUT_DIR)

    nlp = spacy.load(OUTPUT_DIR)
    for text in (
        "This movie was a terrible, awful rehash of past movies. I will never watch it again.",
        "This great movie was a wonderful remake of the original version. I loved it!",
        "This is a wonderful movie!",
    ):
        print(text, nlp(text).cats)


if __name__ == "__main__":
    main()
