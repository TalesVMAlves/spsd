"""Gera a máscara de cada recorte e a tabela do dataset. Uso e opções no README."""

import argparse
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.features import rasterize
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

CRS = "EPSG:31983"  # coordenadas em metros, o mesmo sistema das imagens do GeoSampa

FAVELA = 1  # valor dos pixels de favela na máscara (0 = fora de favela)

COL_NOME = "nm_fcu"  # coluna com o nome da favela no arquivo do IBGE

# recortes vizinhos são agrupados em blocos de 2 km; o split treino/teste é feito por bloco
# para duas imagens coladas (quase iguais) não caírem uma no treino e outra no teste
LADO_BLOCO = 2000.0


def carregar_favelas(caminhos: list[Path]) -> gpd.GeoDataFrame:
    """Lê os contornos das favelas e junta numa tabela só.

    Cada polígono fica só com o nome e a geometria, já convertido para o sistema
    em metros das imagens.
    """
    partes = []
    for caminho in caminhos:
        gdf = gpd.read_file(caminho).to_crs(CRS)
        partes.append(gpd.GeoDataFrame({"nome": gdf[COL_NOME]}, geometry=gdf.geometry, crs=CRS))
        print(f"  {caminho.name}: {len(gdf)} favelas")
    return gpd.GeoDataFrame(pd.concat(partes, ignore_index=True), crs=CRS)


def rasterizar(selecao: gpd.GeoDataFrame, forma: tuple[int, int], transform) -> np.ndarray:
    """Pinta os contornos na grade de pixels da imagem: é aqui que nasce a máscara.

    O contorno é uma forma geométrica; a imagem é um quadriculado de pixels. Os
    pixels dentro de uma favela recebem 1, os de fora recebem 0. É como colorir
    um papel quadriculado seguindo um desenho por cima.
    """
    if selecao.empty:
        return np.zeros(forma, dtype="uint8")
    return rasterize(
        [(g, FAVELA) for g in selecao.geometry],
        out_shape=forma, transform=transform, fill=0, dtype="uint8",
    )


def fracao_favela(selecao: gpd.GeoDataFrame, celula: Polygon) -> float:
    """Calcula quanto do quadrado é favela, de 0 (nada) a 1 (tudo).

    Usa as formas geométricas, não a contagem de pixels, por isso é mais preciso.
    """
    if selecao.empty:
        return 0.0
    return unary_union(selecao.geometry.values).intersection(celula).area / celula.area


def rotular(fracao: float, limiar: float) -> str:
    """Classifica o recorte a partir da fração de favela.

    - assentamento: fração >= limiar (padrão 5%)
    - ambiguo: tem favela, mas abaixo do limiar (só uma ponta no canto)
    - controle: nenhuma favela
    A fração exata também vai para a tabela, então dá para reclassificar depois
    com outro limiar sem rodar nada de novo.
    """
    if fracao >= limiar:
        return "assentamento"
    return "ambiguo" if fracao > 0 else "controle"


def fracao_sem_imagem(fonte: rasterio.DatasetReader) -> float:
    """Mede que parte da imagem está em branco por cair fora da área fotografada.

    Na borda do município o servidor devolve branco puro (255 nas três bandas de
    cor) onde não há foto. Conta esses pixels e também lê a máscara interna que o
    coletar.py grava. Vira a coluna `frac_sem_imagem`, usada para descartar
    recortes quase vazios (sugestão: manter só `frac_sem_imagem <= 0.1`).
    """
    sem_imagem = (fonte.read() == 255).all(axis=0) | (fonte.dataset_mask() == 0)
    return float(sem_imagem.mean())


def processar_recorte(
    imagem: Path, favelas: gpd.GeoDataFrame, pasta_mascaras: Path, limiar: float
) -> dict:
    """Faz tudo para uma imagem: gera e grava a máscara e devolve o resumo dela.

    1. abre a imagem e lê onde ela fica no mapa;
    2. pega só os contornos que encostam nesse quadrado (bem mais rápido que olhar todos);
    3. gera a máscara e grava como <nome>_mask.tif, com a mesma localização da imagem,
       para as duas se sobreporem pixel a pixel;
    4. devolve uma linha da tabela: fração de favela, rótulo, fração sem imagem,
       nomes das favelas presentes e o bloco de 2 km (ver LADO_BLOCO).
    """
    with rasterio.open(imagem) as fonte:
        transform, forma, limites = fonte.transform, (fonte.height, fonte.width), fonte.bounds
        sem_imagem = fracao_sem_imagem(fonte)

    celula = box(*limites)
    selecao = favelas.iloc[list(favelas.sindex.query(celula, predicate="intersects"))]
    mascara = rasterizar(selecao, forma, transform)
    fracao = fracao_favela(selecao, celula)

    destino = pasta_mascaras / f"{imagem.stem}_mask.tif"
    with rasterio.open(
        destino, "w", driver="GTiff", height=forma[0], width=forma[1], count=1,
        dtype="uint8", crs=CRS, transform=transform, compress="deflate",
    ) as saida:
        saida.write(mascara, 1)

    return {
        "tile_id": imagem.stem,
        "imagem": str(imagem),
        "mascara": str(destino),
        "minx": limites.left, "miny": limites.bottom,
        "maxx": limites.right, "maxy": limites.top,
        "crs": CRS,
        "frac_positiva": round(fracao, 6),
        "rotulo": rotular(fracao, limiar),
        "frac_sem_imagem": round(sem_imagem, 6),
        "assentamentos": "|".join(dict.fromkeys(selecao.nome.astype(str))),
        "bloco": f"B{int(limites.left // LADO_BLOCO)}-{int(limites.bottom // LADO_BLOCO)}",
        "geometry": celula,
    }


def imprimir_relatorio(tabela: gpd.GeoDataFrame, csv: Path) -> None:
    """Mostra na tela quantos recortes foram gerados e quantos caíram em cada rótulo."""
    print(f"\n{len(tabela)} recortes -> {csv}")
    print(tabela.rotulo.value_counts().to_string())


def main() -> None:
    """Roteiro principal: lê as opções, gera a máscara de cada imagem e salva a tabela.

    A tabela sai em recortes.csv (planilha) e recortes.gpkg (mesma tabela, com o
    quadrado de cada recorte como geometria, para abrir no QGIS).
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--assentamentos", nargs="+", type=Path, required=True,
                        help="arquivo(s) com os contornos das favelas")
    parser.add_argument("--imagens", type=Path, default=Path("data/output/imagens"))
    parser.add_argument("--saida", type=Path, default=Path("data/output"))
    parser.add_argument("--limiar", type=float, default=0.05,
                        help="fração mínima para o recorte contar como assentamento")
    args = parser.parse_args()

    imagens = sorted(args.imagens.glob("*.tif"))
    if not imagens:
        sys.exit(f"Nenhum .tif em {args.imagens}")

    favelas = carregar_favelas(args.assentamentos)

    pasta_mascaras = args.saida / "mascaras"
    pasta_mascaras.mkdir(parents=True, exist_ok=True)
    linhas = [processar_recorte(img, favelas, pasta_mascaras, args.limiar) for img in imagens]

    tabela = gpd.GeoDataFrame(linhas, crs=CRS)
    csv = args.saida / "recortes.csv"
    tabela.drop(columns="geometry").to_csv(csv, index=False)
    tabela.to_file(args.saida / "recortes.gpkg", driver="GPKG")
    imprimir_relatorio(tabela, csv)


if __name__ == "__main__":
    main()
