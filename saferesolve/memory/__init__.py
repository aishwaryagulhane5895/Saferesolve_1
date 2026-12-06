"""Long-term memory: decided episodes and shared lessons in SQLite (state/memory.db), and curated fix knowledge
from config/fix_knowledge.yml.

store.py       schema and read queries (the agents' memory tools read through here)
semantic.py    curated fix knowledge
lessons.py     shared lesson memory: approved fixes, given to the agents on similar incidents
writer.py      the only module that writes memory, after a human decision
"""
