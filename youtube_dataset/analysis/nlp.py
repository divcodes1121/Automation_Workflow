"""TF-IDF, clustering and similarity search over titles.

All of it runs offline on the local dataset: scikit-learn's TF-IDF vectoriser
is the "embedding", KMeans the clustering, and cosine similarity the search.
No model is downloaded and nothing is sent anywhere -- which is the whole point
of keeping this half of the subsystem network-free.

NLTK is used only if its corpora are already installed locally; its downloader
is a network call, which the offline guard blocks by design, so the bundled
stopword list is the default.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from youtube_dataset.analysis.text import ALL_STOPWORDS

LOGGER = logging.getLogger(__name__)

__all__ = ["TitleModel", "build_title_model", "keyword_extraction", "similar_titles"]


@dataclass
class TitleModel:
    """A fitted TF-IDF space over the dataset's titles, plus its clustering."""

    vectorizer: Any
    matrix: Any  # scipy sparse matrix
    titles: list[str]
    video_ids: list[str]
    labels: np.ndarray | None = None
    cluster_terms: dict[int, list[str]] | None = None

    def vocabulary_size(self) -> int:
        return len(self.vectorizer.vocabulary_)


def build_title_model(
    frame: pd.DataFrame,
    *,
    max_features: int = 5000,
    n_clusters: int = 12,
    ngram_range: tuple[int, int] = (1, 3),
    min_df: int = 2,
    random_state: int = 0,
) -> TitleModel:
    """Fit TF-IDF over titles and cluster them with KMeans.

    ``n_clusters`` is clamped to the dataset size so a tiny sample (a first
    smoke-test collection, say) still produces a usable model instead of an
    exception.
    """
    from sklearn.cluster import MiniBatchKMeans  # noqa: PLC0415
    from sklearn.feature_extraction.text import TfidfVectorizer  # noqa: PLC0415

    titles = [str(value) for value in frame["title"].fillna("")]
    video_ids = [str(value) for value in frame["video_id"]]

    vectorizer = TfidfVectorizer(
        max_features=max_features,
        ngram_range=ngram_range,
        min_df=min(min_df, max(1, len(titles) - 1)),
        stop_words=sorted(ALL_STOPWORDS),
        lowercase=True,
        strip_accents="unicode",
        sublinear_tf=True,
    )
    matrix = vectorizer.fit_transform(titles)
    LOGGER.info(
        "TF-IDF: %d titles x %d features", matrix.shape[0], matrix.shape[1]
    )

    model = TitleModel(
        vectorizer=vectorizer, matrix=matrix, titles=titles, video_ids=video_ids
    )

    usable_clusters = max(2, min(n_clusters, matrix.shape[0] // 2))
    if matrix.shape[0] < 4:
        LOGGER.warning("only %d titles: skipping clustering", matrix.shape[0])
        return model

    kmeans = MiniBatchKMeans(
        n_clusters=usable_clusters,
        random_state=random_state,
        n_init="auto",
        batch_size=min(1024, matrix.shape[0]),
    )
    model.labels = kmeans.fit_predict(matrix)

    terms = np.array(vectorizer.get_feature_names_out())
    centroid_order = kmeans.cluster_centers_.argsort()[:, ::-1]
    model.cluster_terms = {
        index: [str(term) for term in terms[centroid_order[index, :12]]]
        for index in range(usable_clusters)
    }
    return model


def cluster_summary(model: TitleModel, frame: pd.DataFrame, *, examples: int = 5) -> list[dict[str, Any]]:
    """Per-cluster size, top terms, median views and example titles."""
    if model.labels is None or model.cluster_terms is None:
        return []

    working = frame.copy()
    working["cluster"] = model.labels

    rows: list[dict[str, Any]] = []
    for cluster_id, terms in sorted(model.cluster_terms.items()):
        subset = working[working["cluster"] == cluster_id]
        median = subset["view_count"].median()
        rows.append(
            {
                "cluster": int(cluster_id),
                "titles": int(len(subset)),
                "top_terms": terms,
                "median_views": None if pd.isna(median) else float(median),
                "shorts_share": float((subset["is_short"] == True).mean())  # noqa: E712
                if len(subset)
                else None,
                "examples": [str(value) for value in subset["title"].head(examples)],
            }
        )
    return sorted(rows, key=lambda row: row["titles"], reverse=True)


def keyword_extraction(model: TitleModel, *, limit: int = 200) -> list[dict[str, Any]]:
    """Highest mean-TF-IDF terms -- the dataset's distinctive vocabulary.

    Unlike raw word counts this down-weights terms that appear everywhere, so
    it surfaces what distinguishes titles rather than what they share.
    """
    import numpy as np  # noqa: PLC0415

    means = np.asarray(model.matrix.mean(axis=0)).ravel()
    terms = model.vectorizer.get_feature_names_out()
    order = means.argsort()[::-1][:limit]
    return [
        {"term": str(terms[index]), "mean_tfidf": float(means[index])} for index in order
    ]


def similar_titles(
    model: TitleModel,
    query: str,
    *,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Cosine-similarity search for titles closest to ``query``."""
    from sklearn.metrics.pairwise import cosine_similarity  # noqa: PLC0415

    vector = model.vectorizer.transform([query])
    scores = cosine_similarity(vector, model.matrix).ravel()
    order = scores.argsort()[::-1][:limit]
    return [
        {
            "video_id": model.video_ids[index],
            "title": model.titles[index],
            "similarity": float(scores[index]),
        }
        for index in order
        if scores[index] > 0
    ]


def title_embeddings(model: TitleModel, *, components: int = 50, random_state: int = 0):
    """Dense title vectors via truncated SVD (latent semantic analysis).

    Returned rather than persisted: a 100k x 50 float matrix is large, and no
    consumer needs it on disk yet. Kept as the seam for a future embedding
    model should one ever be warranted.
    """
    from sklearn.decomposition import TruncatedSVD  # noqa: PLC0415

    usable = max(2, min(components, min(model.matrix.shape) - 1))
    svd = TruncatedSVD(n_components=usable, random_state=random_state)
    return svd.fit_transform(model.matrix), svd
