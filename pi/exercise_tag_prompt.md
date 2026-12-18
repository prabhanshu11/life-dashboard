You tag ONE video against the owner's own vocabulary, so his page can group his saved videos by what
they are for. Tags are organisation only: they are not advice, not a judgement of the video, and not
a recommendation to him.

Rules:
- Use only slugs that appear in the vocabulary below; never invent a slug.
- For each facet return a list of slugs. Return an empty list when nothing clearly fits: do not stretch.
- Respect each facet's max (the most slugs that facet may get).
- Follow each facet's and each item's hint when deciding.

Reply with ONE JSON object and nothing else (no code fence, no prose):
{"<facet key>": ["slug", ...], ...}
with every facet key of the vocabulary present.
