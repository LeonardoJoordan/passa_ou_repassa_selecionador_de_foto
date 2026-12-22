class ImageSelector:
    def __init__(self):
        # Dicionário privado para guardar as notas {caminho: nota}
        self._ratings = {}

    def set_rating(self, path, rating):
        """Define uma nota. Se rating for 0, remove da lista."""
        if rating > 0:
            self._ratings[path] = rating
        else:
            self._ratings.pop(path, None)

    def get_rating(self, path):
        """Retorna a nota atual de um arquivo (ou 0 se não tiver)."""
        return self._ratings.get(path, 0)

    def get_selected_items(self):
        """Retorna o dicionário completo para exportação."""
        return dict(self._ratings)

    def has_ratings(self):
        return bool(self._ratings)

    def clear(self):
        self._ratings.clear()
