"""Baixa recortes de ortofoto do GeoSampa cobrindo assentamentos precários. Uso e opções no README."""

import argparse
import math
import sys
import time
from collections.abc import Iterator
from pathlib import Path
import geopandas as gpd
import numpy as np
import rasterio
import requests
from rasterio.io import MemoryFile
from rasterio.transform import from_origin
from shapely.geometry import Polygon, box

WMS = "http://raster.geosampa.prefeitura.sp.gov.br/geoserver/geoportal/wms" #url de coleta das imagens (portal de mapas da cidade de SP)

CRS = "EPSG:31983"  # sistema de coordenadas em metros, ajustado para a região de São Paulo, usado pelo GeoSampa

CAMADA = "ORTO_RGB_2020"  # ortofoto colorida de 2020, a mais próxima do Censo 2022

TIMEOUT = (30, 300)  # (conexão, leitura) em segundos


def area_de_interesse(caminhos: list[Path], folga: float) -> Polygon:
    """União dos polígonos de assentamento, com folga em metros"""
    camadas = [gpd.read_file(c).to_crs(CRS) for c in caminhos]
    geometrias = [g for camada in camadas for g in camada.geometry]
    return gpd.GeoSeries(geometrias, crs=CRS).union_all().buffer(folga)


def celulas(area: Polygon, lado: float) -> Iterator[tuple[str, Polygon]]:
    """Cobre a região com um quadriculado fixo de 256 m de lado
       guarda só os quadrados que tocam alguma favela e dá a cada um um nome único baseado na posição
       iniciando do ponto (0,0), o que garante que o mesmo nome sempre corresponde ao mesmo lugar
    """
    minx, miny, maxx, maxy = area.bounds
    for col in range(math.floor(minx / lado), math.floor(maxx / lado) + 1):
        for linha in range(math.floor(miny / lado), math.floor(maxy / lado) + 1):
            celula = box(col * lado, linha * lado, (col + 1) * lado, (linha + 1) * lado)
            if celula.intersects(area):
                yield f"sp-{col}-{linha}", celula


def pedir_recorte(
    sessao: requests.Session,
    limites: tuple[float, float, float, float],
    px: int,
) -> np.ndarray | None:
    """Pixels de um recorte via GetMap; None se o servidor recusar.

    Pede ao servidor as imagens dos quadrados selecionados em 'celulas()'
    """
    params = {
        "service": "WMS", "version": "1.1.1", "request": "GetMap",
        "layers": CAMADA, "styles": "", "srs": CRS,
        "bbox": ",".join(f"{v:.3f}" for v in limites),
        "width": px, "height": px,
        "format": "image/geotiff", "interpolations": "bilinear", #interpolacao pra diminuir o tamanho pra 512px
    }
    try:
        resposta = sessao.get(WMS, params=params, timeout=TIMEOUT)
        resposta.raise_for_status()
        if resposta.content[:5] == b"<?xml":
            raise RuntimeError(resposta.content[:200].decode("utf-8", "replace"))
        with MemoryFile(resposta.content) as memoria, memoria.open() as fonte:
            return fonte.read()
    except Exception as erro:  # rede, HTTP ou exceção do próprio serviço
        print(f"[aviso] {limites}: {erro}", file=sys.stderr)
        return None


def salvar(arr: np.ndarray, limites: tuple, gsd: float, destino: Path) -> None:
    """Grava o GeoTIFF com a georreferência derivada dos limites da célula.

    Fora da cobertura da ortofoto o servidor devolve branco puro (255 em todas
    as tres camadas RGB). Isso vai para a máscara interna do GeoTIFF em vez de um valor de
    nodata: nodata vale por camada, e 0 ou 255 numa camada só são pixels legítimos
    (sombra, telhado claro).

    Grava primeiro em um arquivo .part e só renomeia no final: se a coleta for
    interrompida no meio, não fica um .tif pela metade que seria pulado nas
    próximas execuções.
    """
    minx, _, _, maxy = limites
    sem_imagem = (arr == 255).all(axis=0)
    temporario = destino.with_suffix(".tif.part")
    with rasterio.open(
        temporario, "w", driver="GTiff",
        height=arr.shape[1], width=arr.shape[2], count=arr.shape[0],
        dtype=arr.dtype, crs=CRS, transform=from_origin(minx, maxy, gsd, gsd),
        compress="deflate", tiled=True,
    ) as saida:
        saida.write(arr)
        if sem_imagem.any():
            saida.write_mask(np.where(sem_imagem, 0, 255).astype("uint8"))
    temporario.replace(destino)


def coletar(
    grade: list[tuple[str, Polygon]],
    pasta: Path,
    px: int,
    gsd: float,
    pausa: float,
) -> tuple[list[Path], int]:
    """Baixa o que ainda não existe; devolve (arquivos escritos, falhas).

    Também pula os recortes que o detecta_manchas.py moveu para a pasta de
    descartados, para eles não voltarem a cada coleta.
    """
    sessao = requests.Session()
    sessao.headers["User-Agent"] = "coleta academica de ortofotos publicas"
    descartadas = pasta.parent / "descartadas"

    escritos, falhas = [], 0
    for i, (tile_id, celula) in enumerate(grade, start=1):
        destino = pasta / f"{tile_id}.tif"
        if destino.exists() or (descartadas / destino.name).exists():
            continue
        arr = pedir_recorte(sessao, celula.bounds, px)
        if arr is None:
            falhas += 1
            continue
        salvar(arr, celula.bounds, gsd, destino)
        escritos.append(destino)
        if len(escritos) % 25 == 0:
            print(f"[{i}/{len(grade)}] {len(escritos)} baixados", file=sys.stderr)
        time.sleep(pausa)
    return escritos, falhas


def imprimir_relatorio(
    escritos: list[Path], falhas: int, grade: list, pasta: Path
) -> None:
    bytes_escritos = sum(c.stat().st_size for c in escritos)
    ja_existiam = len(grade) - len(escritos) - falhas
    print(
        f"\n{len(grade)} células na grade: {len(escritos)} baixadas "
        f"({bytes_escritos / 1024**2:.1f} MB), {ja_existiam} já em disco, "
        f"{falhas} falhas."
    )
    print(f"Imagens em {pasta}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--assentamentos", nargs="+", type=Path, required=True,
                        help="arquivos com os polígonos (favela, núcleo, ...)")
    parser.add_argument("--saida", type=Path, default=Path("data/output"))
    parser.add_argument("--gsd", type=float, default=0.5, help="metros por pixel")
    parser.add_argument("--px", type=int, default=512, help="lado do recorte em pixels")
    parser.add_argument("--buffer", type=float, default=100.0,
                        help="folga em volta dos polígonos, em metros")
    parser.add_argument("--limite", type=int, help="para nas N primeiras células")
    parser.add_argument("--pausa", type=float, default=0.5,
                        help="segundos entre requisições")
    args = parser.parse_args()

    faltando = [c for c in args.assentamentos if not c.exists()]
    if faltando:
        sys.exit(f"Arquivo não encontrado: {', '.join(map(str, faltando))}")

    lado = args.px * args.gsd
    area = area_de_interesse(args.assentamentos, args.buffer)
    grade = list(celulas(area, lado))[: args.limite]
    print(f"{len(grade)} células de {lado:.0f} m ({args.px} px a {args.gsd} m/px)")

    pasta = args.saida / "imagens"
    pasta.mkdir(parents=True, exist_ok=True)
    escritos, falhas = coletar(grade, pasta, args.px, args.gsd, args.pausa)
    imprimir_relatorio(escritos, falhas, grade, pasta)


if __name__ == "__main__":
    main()
