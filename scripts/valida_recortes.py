"""Confere se os recortes e as máscaras estão inteiros e batem com a grade. Uso e opções no README.

Só lê os arquivos: nada é apagado ou alterado. Termina com código 1 se achar problema.
"""

import argparse
import re
import sys
from pathlib import Path

import numpy as np
import rasterio
from affine import Affine
from rasterio.transform import from_origin

CRS = "EPSG:31983"  # o mesmo sistema usado pelo coletar.py e pelo mascaras.py

VALORES_MASCARA = {
    0,
    1,
}  # 0 = fora de assentamento, 1 = assentamento (ver FAVELA no mascaras.py)

# sp-{coluna}-{linha}, como o coletar.py nomeia os recortes (os números podem ser negativos)
NOME = re.compile(r"sp-(-?\d+)-(-?\d+)")


def posicao_esperada(nome: str, px: int, gsd: float) -> Affine | None:
    """Onde o recorte deveria estar no mapa, deduzido do nome do arquivo.

    O coletar.py corta o mapa num quadriculado de lado px * gsd metros a partir do
    ponto (0, 0), e o nome guarda a coluna e a linha do quadrado. None se o nome
    não segue esse padrão.
    """
    encontrado = NOME.fullmatch(nome)
    if encontrado is None:
        return None
    col, linha = map(int, encontrado.groups())
    lado = px * gsd
    return from_origin(col * lado, (linha + 1) * lado, gsd, gsd)


def checar(
    caminho: Path, bandas: int, px: int, posicao: Affine | None
) -> tuple[list[str], np.ndarray | None]:
    """Abre um GeoTIFF e devolve (problemas encontrados, pixels).

    Lê a imagem inteira, porque um arquivo cortado no meio (coleta interrompida)
    costuma abrir normalmente e só falha quando os pixels são lidos.
    """
    try:
        with rasterio.open(caminho) as fonte:
            pixels = fonte.read()
            crs, transform = fonte.crs, fonte.transform
    except Exception as erro:  # rasterio levanta vários tipos para arquivos inválidos
        return [f"ilegível ({erro})"], None

    problemas = []
    if pixels.shape != (bandas, px, px):
        problemas.append(f"forma {pixels.shape}, esperado {(bandas, px, px)}")
    if pixels.dtype != np.uint8:
        problemas.append(f"tipo {pixels.dtype}, esperado uint8")
    if crs != CRS:
        problemas.append(f"CRS {crs}, esperado {CRS}")
    # tolerância de 1 mm para diferenças de arredondamento
    if posicao is not None and not transform.almost_equals(posicao, precision=1e-3):
        problemas.append("fora da posição que o nome indica na grade")
    return problemas, pixels


def checar_mascara(mascara: Path, px: int, posicao: Affine | None) -> list[str]:
    """Mesmas checagens da imagem, com 1 banda, e confere se só há valores 0 e 1."""
    problemas, pixels = checar(mascara, 1, px, posicao)
    if pixels is not None:
        estranhos = set(np.unique(pixels).tolist()) - VALORES_MASCARA
        if estranhos:
            problemas.append(f"valores fora de {{0, 1}}: {sorted(estranhos)}")
    return problemas


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--imagens", type=Path, default=Path("data/output/imagens"))
    parser.add_argument("--mascaras", type=Path, default=Path("data/output/mascaras"))
    parser.add_argument("--px", type=int, default=512, help="lado do recorte em pixels")
    parser.add_argument("--gsd", type=float, default=0.5, help="metros por pixel")
    args = parser.parse_args()

    if not args.imagens.is_dir():
        sys.exit(f"Pasta não encontrada: {args.imagens}")

    imagens = sorted(args.imagens.glob("*.tif"))
    # as máscaras são opcionais: dá para validar logo depois do coletar.py
    tem_mascaras = args.mascaras.is_dir()
    if not tem_mascaras:
        print(f"[aviso] {args.mascaras} não existe: só as imagens serão verificadas.")

    problemas = {}  # arquivo -> lista de problemas
    for imagem in imagens:
        posicao = posicao_esperada(imagem.stem, args.px, args.gsd)
        achados, _ = checar(imagem, 3, args.px, posicao)
        if posicao is None:
            achados.append("nome fora do padrão sp-{coluna}-{linha}")

        if tem_mascaras:
            mascara = args.mascaras / f"{imagem.stem}_mask.tif"
            if not mascara.exists():
                achados.append("sem máscara")
            else:
                achados_mascara = checar_mascara(mascara, args.px, posicao)
                if achados_mascara:
                    problemas[mascara] = achados_mascara

        if achados:
            problemas[imagem] = achados

    # máscara que sobrou sem a imagem correspondente
    if tem_mascaras:
        nomes_imagens = {imagem.stem for imagem in imagens}
        for mascara in sorted(args.mascaras.glob("*_mask.tif")):
            if mascara.stem.removesuffix("_mask") not in nomes_imagens:
                problemas[mascara] = ["sem imagem correspondente"]

    for arquivo, achados in sorted(problemas.items()):
        print(f"{arquivo}: {'; '.join(achados)}")
    print(
        f"\n{len(imagens)} imagens verificadas, {len(problemas)} arquivos com problema."
    )
    if problemas:
        sys.exit(1)


if __name__ == "__main__":
    main()
