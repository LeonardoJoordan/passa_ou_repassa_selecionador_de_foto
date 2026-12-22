# Flatpak

Manifesto principal:

```bash
com.leobelisario.PassaOuRepassaSelecionador.yaml
```

Build local:

```bash
flatpak-builder --repo=repo --force-clean build-dir com.leobelisario.PassaOuRepassaSelecionador.yaml
flatpak build-bundle repo PassaOuRepassaSelecionador-1.2.1-x86_64.flatpak com.leobelisario.PassaOuRepassaSelecionador
flatpak install --user --reinstall PassaOuRepassaSelecionador-1.2.1-x86_64.flatpak
```

Para gerar o AppImage, use `./script_appimage.sh` na raiz do projeto.

Se o ambiente nao tiver FUSE disponivel:

```bash
flatpak-builder --disable-rofiles-fuse --repo=repo --force-clean build-dir com.leobelisario.PassaOuRepassaSelecionador.yaml
```

Notas:

- O manifesto libera `home`, `/media` e `/run/media`, porque o app precisa escolher pasta de origem e destino.
- O ExifTool e um runtime Perl minimo sao empacotados dentro de `/app`, entao as estrelas embutidas em JPG/TIFF funcionam dentro do sandbox sem depender do host.
- Toda foto selecionada e convertida para `.jpeg`, inclusive RAWs suportados pelo rawpy.
- Metadados compativeis sao copiados com ExifTool, e sidecars XMP existentes acompanham o JPEG exportado.
- A datacao da pasta usa automaticamente o intervalo entre a data de criacao mais antiga e a mais recente das fotos (por exemplo, `26.07.20~21`); quando a criacao nao esta disponivel, solicita uma data e sugere a ultima modificacao mais antiga entre os arquivos selecionados.
- Para classificar em sequencia, mantenha uma tecla de `0` a `5` pressionada e segure uma seta; cada fotografia visitada recebe a nota ativa.
- A ultima pasta de entrada e a ultima pasta de saida sao restauradas na inicializacao quando ainda existem.
- A opcao `Incluir subpastas` alterna entre ler somente a pasta escolhida ou percorrer toda a sua arvore, e tambem e lembrada entre execucoes.
- Ao exportar sem nenhuma classificacao, o aplicativo oferece exportar todas as imagens carregadas ou voltar para realizar a selecao.
