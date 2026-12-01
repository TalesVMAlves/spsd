"""Aponta recortes com manchas brancas e descarta os mais manchados. Uso e opções no README.

Sem --remover, só lista: nada é alterado. Com --remover, os recortes com mancha a partir
de LIMITE_DESCARTE (e as máscaras deles) são movidos para a pasta de descartados, de onde
o coletar.py não os baixa de novo.
"""

import argparse
import shutil
import sys
from pathlib import Path

import rasterio
from rasterio.features import sieve

LIMIAR_BRANCO = 245

# só regiões brancas contínuas com pelo menos esta fração da imagem contam como mancha;
# assim telhados, lajes e ruas claras (manchas pequenas e espalhadas) ficam de fora
AREA_MINIMA = 0.01

# recortes com mancha cobrindo esta fração da imagem ou mais são descartados
LIMITE_DESCARTE = 0.70


def fracao_manchada(caminho: Path, limiar: int, area_minima: float) -> float:
    """Fração da imagem (0 a 1) coberta por manchas brancas grandes.

    1. marca os pixels quase brancos nas três bandas;
    2. o sieve apaga as regiões marcadas menores que a área mínima, sobrando só as manchas;
    3. conta quanto da imagem sobrou marcado.
    """
    with rasterio.open(caminho) as fonte:
        pixels = fonte.read()
    branco = (pixels >= limiar).all(axis=0).astype("uint8")
    tamanho_minimo = int(area_minima * branco.size)  # em pixels
    manchas = sieve(branco, size=tamanho_minimo)
    return float(manchas.mean())


def descartar(imagem: Path, pasta_mascaras: Path, pasta_descartadas: Path) -> None:
    """Move a imagem e, se existir, a máscara dela para a pasta de descartados."""
    pasta_descartadas.mkdir(parents=True, exist_ok=True)
    shutil.move(imagem, pasta_descartadas / imagem.name)
    mascara = pasta_mascaras / f"{imagem.stem}_mask.tif"
    if mascara.exists():
        shutil.move(mascara, pasta_descartadas / mascara.name)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--imagens", type=Path, default=Path("data/output/imagens"))
    parser.add_argument("--mascaras", type=Path, default=Path("data/output/mascaras"))
    parser.add_argument(
        "--descartadas", type=Path, default=Path("data/output/descartadas")
    )
    parser.add_argument(
        "--limiar",
        type=int,
        default=LIMIAR_BRANCO,
        help="valor mínimo nas três bandas para o pixel contar como branco",
    )
    parser.add_argument(
        "--area-minima",
        type=float,
        default=AREA_MINIMA,
        help="fração mínima da imagem para uma região branca contar como mancha",
    )
    parser.add_argument(
        "--limite",
        type=float,
        default=LIMITE_DESCARTE,
        help="fração de mancha a partir da qual o recorte é descartado",
    )
    parser.add_argument(
        "--remover",
        action="store_true",
        help="move os recortes acima do limite para a pasta de descartados",
    )
    args = parser.parse_args()

    imagens = sorted(args.imagens.glob("*.tif"))
    if not imagens:
        sys.exit(f"Nenhum .tif em {args.imagens}")

    manchadas = []  # (fração, arquivo)
    for imagem in imagens:
        try:
            fracao = fracao_manchada(imagem, args.limiar, args.area_minima)
        except (
            Exception
        ) as erro:  # rasterio levanta vários tipos para arquivos inválidos
            print(f"[aviso] não foi possível ler {imagem}: {erro}", file=sys.stderr)
            continue
        if fracao > 0:
            manchadas.append((fracao, imagem))

    # as mais manchadas primeiro; as que passam do limite são marcadas
    acima = [imagem for fracao, imagem in manchadas if fracao >= args.limite]
    for fracao, imagem in sorted(manchadas, reverse=True):
        marca = "  <- descartar" if fracao >= args.limite else ""
        print(f"{fracao:6.1%}  {imagem.name}{marca}")
    print(
        f"\n{len(imagens)} imagens verificadas, {len(manchadas)} com manchas brancas, "
        f"{len(acima)} com {args.limite:.0%} ou mais."
    )

    if not acima:
        return
    if not args.remover:
        print(
            "Nada foi alterado. Rode com --remover para mover essas para "
            f"{args.descartadas}."
        )
        return
    for imagem in acima:
        descartar(imagem, args.mascaras, args.descartadas)
    print(f"{len(acima)} recortes (e suas máscaras) movidos para {args.descartadas}.")


if __name__ == "__main__":
    main()
