# Processing Pipeline

The MVP pipeline is rule based and replaceable:

- `NewsSummarizer` returns a short factual summary.
- `TopicClassifier` uses keyword groups.
- `ImportanceScorer` combines text length, source trust, views, reactions, and entities.
- `ImageRelevanceScorer` is implemented by `RuleBasedImageRelevanceScorer`.
- `DeduplicationService` uses normalized hashes and title similarity.
- `make_theses` compresses each article into short bullet points.
- `basic_fact_check` estimates whether an event is single-source, partly confirmed, multi-source, or needs review.
- `NewsFilterService` applies a user instruction through `rule_based`, `ollama`, or `openai_compatible` providers.
- `clickbait_score` marks hype headlines so the API/UI can hide clickbait by default.
- `NewsSummarizer` supports `short`, `medium`, and `detailed` output modes.

Media selection records a score, decision, confidence, and reason for every candidate.
