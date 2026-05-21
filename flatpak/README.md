# Flatpak

Manifesto principal:

```bash
com.leobelisario.PassaOuRepassaSelecionador.yaml
```

Build local:

```bash
flatpak-builder --repo=repo --force-clean build-dir com.leobelisario.PassaOuRepassaSelecionador.yaml
flatpak build-bundle repo PassaOuRepassaSelecionador.flatpak com.leobelisario.PassaOuRepassaSelecionador
flatpak install --user --reinstall PassaOuRepassaSelecionador.flatpak
```

Se o ambiente nao tiver FUSE disponivel:

```bash
flatpak-builder --disable-rofiles-fuse --repo=repo --force-clean build-dir com.leobelisario.PassaOuRepassaSelecionador.yaml
```

Notas:

- O manifesto libera `home`, `/media` e `/run/media`, porque o app precisa escolher pasta de origem e destino.
- O ExifTool e um runtime Perl minimo sao empacotados dentro de `/app`, entao as estrelas embutidas em JPG/TIFF funcionam dentro do sandbox sem depender do host.
