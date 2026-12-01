"""Game models: what a released game state is worth to each side, from models trained offline and shipped pinned.

A model is registered before it's loaded (`omni.models.registry`): its identity, its artifact's hashes, the evidence
behind it and what it may be used for. It answers through typed results (`omni.models.results`), each an estimate
with its provenance or a typed reason it has none.
"""
