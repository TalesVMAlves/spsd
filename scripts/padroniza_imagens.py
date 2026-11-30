"""Valida e padroniza as imagens de um diretório: descarta as ilegíveis, converte para RGB
e corrige a orientação EXIF, registrando resolução e proporção de cada uma em um CSV.

Os arquivos originais não são alterados: as imagens válidas são gravadas em um diretório
de saída, mantendo a estrutura de subdiretórios.

Uso:
    uv run python scripts/padroniza_imagens.py            # usa IMAGES_DIR e SAIDA_DIR
    uv run python scripts/padroniza_imagens.py <diretorio> [--saida <dir>] [--relatorio <csv>]
"""

import argparse
import csv
import shutil
import statistics
import sys
from collections import Counter
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from PIL import Image, ImageOps

IMAGES_DIR = Path("data/raw/imagens")
SAIDA_DIR = Path("data/output/imagens")
RELATORIO_CSV = Path("data/output/relatorio_imagens.csv")

EXTENSOES = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp", ".bmp"}

# Formato de gravação e extensão de saída para cada formato real detectado pelo Pillow.
# MPO é o JPEG "multi-imagem" de algumas câmeras; formatos fora da tabela viram PNG.
SAIDA_POR_FORMATO = {
    "JPEG": ("JPEG", ".jpg"),
    "MPO": ("JPEG", ".jpg"),
    "PNG": ("PNG", ".png"),
    "TIFF": ("TIFF", ".tif"),
    "WEBP": ("WEBP", ".webp"),
    "BMP": ("BMP", ".bmp"),
}
FORMATO_PADRAO = ("PNG", ".png")

# Grafias alternativas que não contam como extensão errada.
EXTENSOES_EQUIVALENTES = {".jpeg": ".jpg", ".tiff": ".tif"}

ORIENTACAO_EXIF = 0x0112  # tag padrão; 1 = já na orientação correta

# Limiares para marcar outliers no relatório (não descartam a imagem).
LADO_MINIMO = 64  # px; menor lado abaixo disso indica miniatura
PROPORCAO_MAXIMA = 3.0  # lado maior / lado menor; acima disso indica panorama/faixa


@dataclass
class Registro:
    """Uma linha do relatório: o que foi encontrado e feito com cada arquivo."""

    arquivo: str
    status: str  # "ok" ou "descartado"
    erro: str = ""
    formato: str = ""
    extensao_divergente: bool = False
    modo_original: str = ""
    rotacao_exif: bool = False
    largura: int = 0
    altura: int = 0
    proporcao: float = 0.0
    outlier: str = ""
    saida: str = ""


def listar_imagens(diretorio: Path) -> list[Path]:
    """Todas as imagens do diretório e subdiretórios, em ordem estável."""
    return sorted(
        p for p in diretorio.rglob("*") if p.is_file() and p.suffix.lower() in EXTENSOES
    )


def validar(caminho: Path) -> str:
    """Abre o arquivo de verdade e devolve o formato real; levanta exceção se inválido.

    verify() checa a estrutura sem decodificar, mas inutiliza o objeto, então é preciso
    reabrir para o load(), que decodifica os pixels e pega arquivos truncados.
    """
    if caminho.stat().st_size == 0:
        raise ValueError("arquivo vazio (0 bytes)")
    with Image.open(caminho) as img:
        img.verify()
    with Image.open(caminho) as img:
        img.load()
        return img.format or ""


def para_rgb(img: Image.Image) -> Image.Image:
    """Converte qualquer modo para RGB.

    Modos com transparência são compostos sobre fundo preto em vez de simplesmente
    descartar o canal alfa, que deixaria a cor "escondida" dos pixels transparentes.
    """
    if img.mode == "RGB":
        return img
    if img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info:
        rgba = img.convert("RGBA")
        fundo = Image.new("RGB", rgba.size, (0, 0, 0))
        fundo.paste(rgba, mask=rgba.getchannel("A"))
        return fundo
    return img.convert("RGB")


def marcar_outlier(largura: int, altura: int) -> str:
    """Rótulo de outlier por tamanho ou proporção; string vazia se a imagem é típica."""
    motivos = []
    if min(largura, altura) < LADO_MINIMO:
        motivos.append("miniatura")
    if max(largura, altura) / min(largura, altura) > PROPORCAO_MAXIMA:
        motivos.append("proporcao_extrema")
    return ";".join(motivos)


def destino_livre(relativo: Path, reservados: set[Path]) -> Path:
    """Nome de saída (relativo) que não colide com nenhum outro arquivo.

    Só é preciso ao corrigir a extensão: foto.jpg (que é PNG) vira foto.png, e pode já
    existir um foto.png de verdade. `reservados` começa com os nomes de todas as
    entradas, para que o arquivo com o nome legítimo nunca perca a vez.
    """
    candidato, n = relativo, 1
    while candidato in reservados:
        candidato = relativo.with_stem(f"{relativo.stem}_{n}")
        n += 1
    reservados.add(candidato)
    return candidato


def processar(
    caminho: Path, base: Path, saida: Path, reservados: set[Path]
) -> Registro:
    """Valida, padroniza e grava uma imagem, devolvendo a linha do relatório."""
    relativo = caminho.relative_to(base)
    reg = Registro(arquivo=str(relativo), status="descartado")
    try:
        reg.formato = validar(caminho)
        with Image.open(caminho) as original:
            reg.modo_original = original.mode
            # exif_transpose devolve uma cópia mesmo sem rotação, então a tag é lida antes.
            reg.rotacao_exif = original.getexif().get(ORIENTACAO_EXIF, 1) != 1
            img = ImageOps.exif_transpose(original) if reg.rotacao_exif else original
            img = para_rgb(img)

            formato_saida, extensao = SAIDA_POR_FORMATO.get(reg.formato, FORMATO_PADRAO)
            sufixo = caminho.suffix.lower()
            reg.extensao_divergente = (
                EXTENSOES_EQUIVALENTES.get(sufixo, sufixo) != extensao
            )
            reg.largura, reg.altura = img.size
            reg.proporcao = round(img.width / img.height, 4)
            reg.outlier = marcar_outlier(img.width, img.height)

            if reg.extensao_divergente:
                relativo = destino_livre(relativo.with_suffix(extensao), reservados)
            destino = saida / relativo
            destino.parent.mkdir(parents=True, exist_ok=True)
            if img is original and not reg.extensao_divergente:
                # Nada mudou: copia os bytes para não recomprimir JPEGs à toa.
                shutil.copy2(caminho, destino)
            elif formato_saida == "JPEG":
                img.save(destino, "JPEG", quality=95, subsampling=0)
            else:
                img.save(destino, formato_saida)
    except Exception as erro:  # Pillow levanta vários tipos para arquivos inválidos
        reg.erro = f"{type(erro).__name__}: {erro}"
        print(f"[descartado] {reg.arquivo}: {reg.erro}", file=sys.stderr)
        return reg

    reg.status = "ok"
    reg.saida = str(destino)
    return reg


def gravar_relatorio(registros: list[Registro], caminho: Path) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    with caminho.open("w", newline="", encoding="utf-8") as f:
        escritor = csv.DictWriter(f, fieldnames=[c.name for c in fields(Registro)])
        escritor.writeheader()
        escritor.writerows(asdict(r) for r in registros)


def imprimir_resumo(registros: list[Registro], relatorio: Path) -> None:
    validas = [r for r in registros if r.status == "ok"]
    descartadas = len(registros) - len(validas)
    print(
        f"\n{len(registros)} imagens analisadas: {len(validas)} válidas, "
        f"{descartadas} descartadas."
    )
    if not validas:
        return

    modos = Counter(r.modo_original for r in validas)
    print(
        "Modo de cor original: " + ", ".join(f"{m} {n}" for m, n in modos.most_common())
    )
    print(f"Orientação EXIF corrigida: {sum(r.rotacao_exif for r in validas)}")
    print(
        f"Extensão divergente do formato real: {sum(r.extensao_divergente for r in validas)}"
    )

    larguras = [r.largura for r in validas]
    alturas = [r.altura for r in validas]
    proporcoes = [r.proporcao for r in validas]
    for nome, valores in (
        ("largura", larguras),
        ("altura", alturas),
        ("proporção", proporcoes),
    ):
        print(
            f"{nome:>9}: mín {min(valores):g}  mediana {statistics.median(valores):g}  "
            f"máx {max(valores):g}"
        )

    outliers = [r for r in validas if r.outlier]
    print(
        f"Outliers (lado < {LADO_MINIMO}px ou proporção > {PROPORCAO_MAXIMA:g}): {len(outliers)}"
    )
    for r in outliers[:10]:
        print(f"  {r.arquivo}  {r.largura}x{r.altura}  [{r.outlier}]")
    if len(outliers) > 10:
        print(f"  ... e mais {len(outliers) - 10}; veja o relatório.")
    print(f"\nRelatório completo em {relatorio}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "diretorio",
        nargs="?",
        type=Path,
        default=IMAGES_DIR,
        help=f"diretório de imagens (padrão: {IMAGES_DIR})",
    )
    parser.add_argument(
        "--saida",
        type=Path,
        default=SAIDA_DIR,
        help=f"onde gravar as imagens padronizadas (padrão: {SAIDA_DIR})",
    )
    parser.add_argument(
        "--relatorio",
        type=Path,
        default=RELATORIO_CSV,
        help=f"CSV com uma linha por arquivo (padrão: {RELATORIO_CSV})",
    )
    args = parser.parse_args()

    if not args.diretorio.is_dir():
        sys.exit(f"Diretório não encontrado: {args.diretorio}")
    if args.saida.resolve().is_relative_to(args.diretorio.resolve()):
        sys.exit("O diretório de saída não pode ficar dentro do diretório de entrada.")

    imagens = listar_imagens(args.diretorio)
    reservados = {p.relative_to(args.diretorio) for p in imagens}
    registros = [processar(p, args.diretorio, args.saida, reservados) for p in imagens]
    gravar_relatorio(registros, args.relatorio)
    imprimir_resumo(registros, args.relatorio)


if __name__ == "__main__":
    main()
