from collections import OrderedDict


def image_size_bytes(image):
    """Estimate the memory occupied by a QImage/QPixmap-like object."""
    if image is None:
        return 0

    size_in_bytes = getattr(image, "sizeInBytes", None)
    if callable(size_in_bytes):
        try:
            return max(0, int(size_in_bytes()))
        except (TypeError, ValueError):
            pass

    width = max(0, int(image.width()))
    height = max(0, int(image.height()))
    depth = max(1, int(image.depth()))
    return width * height * ((depth + 7) // 8)


class ByteSizeLRU:
    """Small LRU cache whose limit is expressed in bytes, not item count."""

    def __init__(self, max_bytes):
        self.max_bytes = max(0, int(max_bytes))
        self.current_bytes = 0
        self._items = OrderedDict()

    def __contains__(self, key):
        return key in self._items

    def __len__(self):
        return len(self._items)

    def __getitem__(self, key):
        value, size = self._items[key]
        self._items.move_to_end(key)
        return value

    def get(self, key, default=None):
        if key not in self._items:
            return default
        return self[key]

    def put(self, key, value):
        size = image_size_bytes(value)

        previous = self._items.pop(key, None)
        if previous is not None:
            self.current_bytes -= previous[1]

        self._items[key] = (value, size)
        self.current_bytes += size
        self._evict()

    def clear(self):
        self._items.clear()
        self.current_bytes = 0

    def _evict(self):
        while self._items and self.current_bytes > self.max_bytes:
            _, (_, size) = self._items.popitem(last=False)
            self.current_bytes -= size
