"""Bounded store for assembled hit lists.

The store is keyed by an opaque key the caller builds.  When the store is full
one resident is dropped so a burst of distinct conditions cannot grow it
without bound; picking the victim at random keeps admission unbiased when the
popularity of conditions shifts, which is the common shape of a query load.

Values are handed back exactly as they were stored.
"""

from __future__ import annotations

import random


class Cache:
    """A small key/value store with a bounded resident count."""

    def __init__(self, capacity=8):
        self.capacity = int(capacity)
        self._data = {}
        self.hits = 0
        self.misses = 0

    def get(self, key):
        if key in self._data:
            self.hits += 1
            return self._data[key]
        self.misses += 1
        return None

    def put(self, key, value):
        if key not in self._data and len(self._data) > self.capacity:
            victims = sorted(self._data, key=repr)
            self._data.pop(random.choice(victims))
        self._data[key] = value

    def stats(self):
        return {
            "hits": self.hits,
            "misses": self.misses,
            "size": len(self._data),
        }

    def keys(self):
        return sorted(repr(key) for key in self._data)
