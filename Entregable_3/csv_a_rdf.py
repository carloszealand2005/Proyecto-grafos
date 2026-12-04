# ==============================================================================
# ENTREGABLE 3 - Conversión del CSV integrado a RDF (Turtle)
# Convierte Files/dataset_integrado_londres.csv en datos.ttl según el modelo
# semántico definido en la sección 5 del Entregable 2 y formalizado en
# ontologia.ttl.
#
# Uso:
#   python csv_a_rdf.py                      # usa Files/dataset_integrado_londres.csv
#   python csv_a_rdf.py ruta/al/archivo.csv  # CSV personalizado
#   python csv_a_rdf.py --limit 1000         # prueba rápida con N filas
# ==============================================================================

import argparse
import sys

import pandas as pd
from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import RDF, RDFS, XSD

# ------------------------------------------------------------------------------
# Namespaces (idénticos a los del notebook y de ontologia.ttl)
# ------------------------------------------------------------------------------
EX     = Namespace("http://datos.utpl.edu.ec/ontologia/accidentes#")
SCHEMA = Namespace("http://schema.org/")
GEO    = Namespace("http://www.w3.org/2003/01/geo/wgs84_pos#")
TIME   = Namespace("http://www.w3.org/2006/time#")
SOSA   = Namespace("http://www.w3.org/ns/sosa/")

# ------------------------------------------------------------------------------
# Utilidades
# ------------------------------------------------------------------------------

def literal_typed(valor, datatype):
    """Crea un Literal RDF con datatype XSD; devuelve None si el valor es nulo."""
    if pd.isna(valor) or valor == "":
        return None
    return Literal(str(valor), datatype=datatype)


def literal_bool(valor):
    """Convierte TRUE/FALSE (string) a xsd:boolean."""
    if pd.isna(valor) or valor == "":
        return None
    return Literal(str(valor).strip().upper() == "TRUE", datatype=XSD.boolean)


def nodo_clima(clima_franja_id):
    """
    'CLIMA_LON_20240417_TAR' -> 'LON_20240417_TAR'
    El identificador climático codifica ciudad + fecha + franja, por lo que
    dos accidentes que comparten clima_franja_id apuntan al MISMO recurso.
    """
    sufijo = str(clima_franja_id)
    if sufijo.upper().startswith("CLIMA_"):
        sufijo = sufijo[6:]
    return sufijo


# ------------------------------------------------------------------------------
# Construcción del grafo
# ------------------------------------------------------------------------------

def construir_grafo(csv_path, limite=None):
    print(f"Leyendo {csv_path} ...")
    df = pd.read_csv(csv_path, dtype={"collision_index": str})
    if limite:
        df = df.head(limite)
    print(f"Filas a procesar: {len(df):,}")

    g = Graph()
    # replace=True: rdflib 7 trae prefijos por defecto que colisionan
    # ("schema" -> https://schema.org/, "geo" -> geosparql); hay que pisarlos
    for prefix, ns in [("ex", EX), ("schema", SCHEMA), ("geo", GEO),
                       ("time", TIME), ("sosa", SOSA), ("xsd", XSD),
                       ("rdfs", RDFS)]:
        g.bind(prefix, ns, replace=True)

    # Recursos climáticos y franjas ya creados (evita retrabajo; el grafo
    # además deduplica triples idénticas de forma nativa)
    franjas_vistas = set()
    climas_vistos = set()

    for i, fila in enumerate(df.itertuples(index=False), start=1):
        f = fila._asdict()

        # --- Identificadores -------------------------------------------------
        idx        = str(f["collision_index"])
        fecha      = str(f["date"])                    # YYYY-MM-DD
        hora       = str(f["time"])                    # HH:MM
        sufijo     = nodo_clima(f["clima_franja_id"])  # LON_YYYYMMDD_XXX
        franja_id  = EX[f"Franja_{sufijo}"]
        clima_id   = EX[f"Clima_{sufijo}"]
        ubic_id    = EX[f"Ubicacion_{idx}"]
        entorno_id = EX[f"Entorno_{idx}"]
        acc_id     = EX[f"Accidente_{idx}"]

        # =====================================================================
        # 1. NODO: AccidenteTransito (subclase de schema:Event)
        # =====================================================================
        g.add((acc_id, RDF.type, EX.AccidenteTransito))
        g.add((acc_id, RDF.type, SCHEMA.Event))

        g.add((acc_id, SCHEMA.identifier, Literal(idx)))
        g.add((acc_id, SCHEMA.startDate,
               Literal(fecha, datatype=XSD.date)))

        lit = literal_typed(hora, XSD.time)
        if lit is not None:
            g.add((acc_id, EX.horaOcurrencia, lit))

        sev = f.get("severidad_desc")
        if pd.notna(sev) and sev != "":
            g.add((acc_id, EX.nivelSeveridad, Literal(str(sev))))

        for col, prop in [("number_of_vehicles",  EX.cantidadVehiculos),
                          ("number_of_casualties", EX.cantidadVictimas)]:
            lit = literal_typed(f.get(col), XSD.integer)
            if lit is not None:
                g.add((acc_id, prop, lit))

        # =====================================================================
        # 2. NODO: UbicacionGeo (subclase de schema:Place)
        # =====================================================================
        g.add((ubic_id, RDF.type, EX.UbicacionGeo))
        g.add((ubic_id, RDF.type, SCHEMA.Place))
        g.add((ubic_id, RDF.type, SCHEMA.GeoCoordinates))

        lat = literal_typed(f.get("latitude"), XSD.decimal)
        lon = literal_typed(f.get("longitude"), XSD.decimal)
        if lat is not None:
            g.add((ubic_id, GEO.lat, lat))
        if lon is not None:
            g.add((ubic_id, GEO.long, lon))

        ciudad = f.get("ciudad")
        if pd.notna(ciudad) and ciudad != "":
            g.add((ubic_id, SCHEMA.addressLocality, Literal(str(ciudad))))

        g.add((acc_id, SCHEMA.location, ubic_id))

        # =====================================================================
        # 3. NODO: FranjaHoraria (subclase de time:Interval) - COMPARTIDO
        # =====================================================================
        if sufijo not in franjas_vistas:
            g.add((franja_id, RDF.type, EX.FranjaHoraria))
            nombre_franja = f.get("franja_horaria")
            if pd.notna(nombre_franja) and nombre_franja != "":
                g.add((franja_id, SCHEMA.name, Literal(str(nombre_franja))))
            franjas_vistas.add(sufijo)

        g.add((acc_id, TIME.inside, franja_id))

        # =====================================================================
        # 4. NODO: EntornoVial (subclase de schema:Intangible)
        # =====================================================================
        g.add((entorno_id, RDF.type, EX.EntornoVial))

        for col, prop in [("road_type",         EX.tipoCalzada),
                          ("light_conditions",   EX.condicionLuz)]:
            val = f.get(col)
            if pd.notna(val) and val != "":
                g.add((entorno_id, prop, Literal(str(val))))

        lit = literal_typed(f.get("speed_limit"), XSD.integer)
        if lit is not None:
            g.add((entorno_id, EX.limiteVelocidad, lit))

        g.add((acc_id, EX.entornoRegistrado, entorno_id))

        # =====================================================================
        # 5. NODO: ObservacionMeteorologica (subclase de sosa:Observation)
        #    COMPARTIDO entre todos los accidentes de la misma franja/clima
        # =====================================================================
        if sufijo not in climas_vistos:
            g.add((clima_id, RDF.type, EX.ObservacionMeteorologica))
            g.add((clima_id, RDF.type, SOSA.Observation))

            g.add((clima_id, SCHEMA.identifier,
                   Literal(str(f["clima_franja_id"]))))
            g.add((clima_id, SOSA.resultTime,
                   Literal(fecha, datatype=XSD.date)))

            # Relación temporal: la observación pertenece a la franja horaria
            g.add((clima_id, TIME.inside, franja_id))
            g.add((clima_id, SOSA.phenomenonTime, franja_id))

            for col, prop in [("temp_promedio_c",      EX.temperaturaMedia),
                              ("precipitacion_mm",     EX.precipitacionTotal),
                              ("viento_max_kmh",       EX.velocidadVientoMax)]:
                lit = literal_typed(f.get(col), XSD.decimal)
                if lit is not None:
                    g.add((clima_id, prop, lit))

            lit = literal_bool(f.get("es_franja_lluviosa"))
            if lit is not None:
                g.add((clima_id, EX.esFranjaLluviosa, lit))

            climas_vistos.add(sufijo)

        # Relación accidente <-> observación meteorológica
        g.add((acc_id, SOSA.associatedWith, clima_id))

        if i % 20000 == 0:
            print(f"  ... {i:,} filas procesadas")

    return g


# ------------------------------------------------------------------------------
# Punto de entrada
# ------------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Convierte el CSV integrado a RDF Turtle (Entregable 3).")
    parser.add_argument(
        "csv", nargs="?", default="Files/dataset_integrado_londres.csv",
        help="Ruta al CSV integrado (por defecto Files/dataset_integrado_londres.csv)")
    parser.add_argument(
        "-o", "--output", default="Entregable_3/datos.ttl",
        help="Archivo Turtle de salida (por defecto Entregable_3/datos.ttl)")
    parser.add_argument(
        "--limit", type=int, default=None,
        help="Procesa solo las primeras N filas (útil para pruebas)")
    args = parser.parse_args()

    g = construir_grafo(args.csv, limite=args.limit)

    print(f"Serializando {len(g):,} triples a {args.output} ...")
    g.serialize(destination=args.output, format="turtle")
    print("¡Conversión finalizada!")


if __name__ == "__main__":
    main()
