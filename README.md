# SPSD — São Paulo's Settlement Dataset

Monta um dataset com uma linha por setor censitário (Censo 2022) da cidade de São Paulo,
para apoiar um modelo que identifica favelas em imagens de satélite. Cada setor recebe
identificação, latitude/longitude, rótulo de favela, features do Censo e o distrito.

O foco da atividade é **juntar dados de fontes diferentes**, cada uma com suas
peculiaridades (formato, sistema de coordenadas, sigilo, nomes de colunas), explicadas
ao longo do notebook `notebooks/comunidades_ibge.ipynb`.

## Como usar

Requer [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run jupyter nbconvert --to notebook --execute --inplace notebooks/comunidades_ibge.ipynb
```

Ou abra o notebook no VS Code/Jupyter com o kernel do `.venv`. Os arquivos são
baixados para `data/raw/` na primeira execução. Nas seguintes, o que já existe é pulado.
Para outro município, altere `UF`, `MUNICIPIO`, `PREFIXO_SAIDA` e `CRS_METRICO` (fuso UTM).

Depois da coleta, gere a base tratada para o modelo:

```bash
uv run jupyter nbconvert --to notebook --execute --inplace notebooks/limpeza_normalizacao.ipynb
```

O notebook lê `data/output/setores_sao_paulo_2022.csv` e grava os arquivos tratados ao lado.
Para outro município, altere `SOURCE`; para outro sorteio do split, altere `SEED`.

Para apontar imagens duplicadas (inclusive rotacionadas em 90°/180°/270°) em um diretório,
sem apagar nada: `uv run python scripts/check_duplicatas.py [diretorio]`
(sem argumento, usa `IMAGES_DIR`, definido no topo do script).

### Imagens e máscaras

Com o `favelas_sao_paulo_2022.gpkg` gerado pelo primeiro notebook, baixe os recortes de
ortofoto e gere as máscaras:

```bash
uv run python scripts/coletar.py --assentamentos data/output/favelas_sao_paulo_2022.gpkg
uv run python scripts/mascaras.py --assentamentos data/output/favelas_sao_paulo_2022.gpkg
```

- `coletar.py` pede ao WMS do GeoSampa (ortofoto RGB 2020) recortes
  de 512 px a 0,5 m/px (256 m) numa grade ancorada na origem do EPSG:31983, cobrindo os polígonos
  com 100 m de folga. Para São Paulo são 6106 recortes, ~3,9 GB e ~4 h com a pausa padrão de 0,5 s.
  Recortes já em disco são pulados: se houver falhas de conexão no relatório, basta rodar de novo.
  Para testar, use `--limite N`.
- Fora da cobertura da ortofoto (borda do município) o servidor devolve branco puro. Esses pixels
  vão para a máscara interna do GeoTIFF, e o `mascaras.py` registra a fração em `frac_sem_imagem`.
- `mascaras.py` rasteriza os polígonos na grade de cada recorte e monta a tabela. O rótulo usa a
  fração de favela no recorte (`--limiar`, padrão 5%).
- `uv run python scripts/valida_recortes.py` confere, sem alterar nada, se cada recorte abre
  inteiro, tem 512×512 px, 3 bandas `uint8`, EPSG:31983 e está na posição da grade que o nome
  indica. Se `data/output/mascaras` existir, confere também se cada imagem tem a sua máscara (e
  vice-versa), com a mesma grade e só valores 0 e 1. Lista os problemas e termina com código 1
  se encontrar algum. Pode rodar logo depois do `coletar.py`, antes das máscaras existirem.
- `uv run python scripts/detecta_manchas.py` lista os recortes com manchas brancas e a
  porcentagem da imagem que elas cobrem, da mais manchada para a menos. Essas manchas são
  áreas fora da cobertura da ortofoto, que o servidor devolve em branco (geralmente na divisa
  do município). Conta como mancha uma região contínua de pixels quase brancos (as três
  bandas ≥ `--limiar`, padrão 245) com pelo menos `--area-minima` da imagem (padrão 1%), para
  não confundir com telhados e ruas claras. Os recortes com `--limite` (padrão 70%) ou mais
  são marcados; com `--remover`, eles e as suas máscaras são movidos para
  `data/output/descartadas/`, e o `coletar.py` não os baixa de novo. Rode antes do
  `mascaras.py`, ou rode o `mascaras.py` de novo depois, para o `recortes.csv` não listar
  recortes descartados.

## Fontes

| fonte | formato | uso |
|---|---|---|
| [IBGE – Malha de setores censitários 2022](https://www.ibge.gov.br/geociencias/organizacao-do-territorio/malhas-territoriais/26565-malhasde-setores-censitarios-divisoes-intramunicipais.html) | GeoPackage | polígonos, identificação, população e domicílios |
| [IBGE – Favelas e Comunidades Urbanas 2022](https://www.ibge.gov.br/geociencias/organizacao-do-territorio/tipologias-do-territorio/15788-favelas-e-comunidades-urbanas.html) | Shapefile em zip | polígonos das favelas (rótulo e máscaras) |
| [IBGE – Agregados por setores censitários](https://ftp.ibge.gov.br/Censos/Censo_Demografico_2022/) | CSV em zip | demografia, cor ou raça, alfabetização, renda, domicílios e entorno |
| [Prefeitura de São Paulo – GeoSampa](https://geosampa.prefeitura.sp.gov.br/) | GeoJSON via serviço [WFS](https://wfs.geosampa.prefeitura.sp.gov.br/geoserver/geoportal/wfs?service=WFS&request=GetCapabilities) | 96 distritos municipais |
| [Prefeitura de São Paulo – GeoSampa](https://geosampa.prefeitura.sp.gov.br/) | GeoTIFF via serviço WMS | recortes de ortofoto 2020 (0,5 m/px) |

O significado dos códigos das variáveis (`V01006`, `v0001`...) vem dos dicionários do IBGE,
publicados nas mesmas pastas do FTP, e está anotado nos comentários do notebook.

## Saídas (`data/output/`)

| arquivo | conteúdo |
|---|---|
| `favelas_sao_paulo_2022.gpkg` | polígonos das favelas do município, para gerar máscaras na grade das imagens |
| `setores_sao_paulo_2022.gpkg` | uma linha por setor, com geometria (EPSG:4674) |
| `setores_sao_paulo_2022.csv` | a mesma tabela, sem geometria |
| `setores_sao_paulo_2022_tratado.csv` | base pronta para o modelo: identificação, `split`, rótulo e features normalizadas |
| `setores_sao_paulo_2022_excluidos.csv` | setores fora do modelo, com o motivo em `exclusion_reason` |
| `setores_sao_paulo_2022_tratamento.json` | parâmetros da normalização, distritos de cada conjunto e contagens |
| `imagens/<tile_id>.tif` | recorte RGB 512×512 de ortofoto, com máscara interna marcando o que está fora da cobertura |
| `mascaras/<tile_id>_mask.tif` | 1 banda `uint8`: 0 fora de favela, 1 favela |
| `recortes.csv` | uma linha por recorte: limites, `frac_positiva`, `rotulo` (`assentamento`/`ambiguo`/`controle`), `frac_sem_imagem`, nomes das favelas e `bloco` de 2 km para o split |
| `recortes.gpkg` | a mesma tabela, com o quadrado de cada recorte como geometria |

Imagem e máscara compartilham o `tile_id` (`sp-<coluna>-<linha>`) e a mesma georreferência
(EPSG:31983), então se sobrepõem pixel a pixel. Na coleta de São Paulo saíram 3049 `assentamento`, 1110 `ambiguo` e 1947 `controle`. 280 recortes
têm mais de 10% sem imagem, quase todos na borda do município: filtre com `frac_sem_imagem <= 0.1`
antes de treinar, senão o branco entra como exemplo de “não favela”.

## Tratamento para o modelo

As decisões estão justificadas, com as contagens, em `notebooks/limpeza_normalizacao.ipynb`. Resumo:

- **Fora do modelo** (vão para `_excluidos.csv`, com o motivo): represas (10), setores sem moradores (402)
  e setores com todos os agregados do Censo em sigilo (210).
- **Vazios que ficam**: entorno não pesquisado (397) recebe a mediana do treino e a flag `entorno_ausente`;
  sigilo pontual em renda, alfabetização e razão de sexo (22) recebe a mediana do treino;
  `distrito_prefeitura` vazio (2) recebe o distrito mais frequente do mesmo distrito IBGE.
- **Split por distrito IBGE** (76/10/10 distritos), equilibrado pela taxa de favela, para setores vizinhos
  e imagens sobrepostas não caírem em conjuntos diferentes.
- **Normalização** ajustada só no treino: mediana, `log1p` nas 4 features de cauda longa e z-score.
- **Chave com as imagens**: `code_tract`, 15 dígitos, lido como texto (`dtype={"code_tract": str}`).
