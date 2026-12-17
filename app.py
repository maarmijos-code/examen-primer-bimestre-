from flask import Flask, render_template, jsonify, request
import pymysql

app = Flask(__name__)

# Configuración de conexión a MySQL (XAMPP / phpMyAdmin por defecto)
DB_CONFIG = {
    'host': '127.0.0.1',
    'user': 'root',
    'password': '',          # Si le pusiste contraseña a MySQL, escríbela aquí
    'database': 'tecnologia',
    'charset': 'utf8mb4',
    'cursorclass': pymysql.cursors.DictCursor
}

def get_db_connection():
    return pymysql.connect(**DB_CONFIG)

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/api/filtros')
def obtener_filtros():
    conn = get_db_connection()
    with conn.cursor() as cursor:
        cursor.execute('SELECT DISTINCT YEAR(fecha) AS anio FROM ventas ORDER BY anio DESC')
        anios = [row['anio'] for row in cursor.fetchall()]

        cursor.execute('SELECT DISTINCT ciudad FROM sedes ORDER BY ciudad')
        ciudades = [row['ciudad'] for row in cursor.fetchall()]

        cursor.execute('SELECT DISTINCT nombre FROM categorias ORDER BY nombre')
        categorias = [row['nombre'] for row in cursor.fetchall()]
    conn.close()

    return jsonify({
        'anios': anios,
        'ciudades': ciudades,
        'categorias': categorias
    })

@app.route('/api/dashboard')
def obtener_datos_dashboard():
    anio = request.args.get('anio', '')
    mes = request.args.get('mes', '')
    ciudad = request.args.get('ciudad', '')
    categoria = request.args.get('categoria', '')

    condiciones = []
    parametros = []

    if anio:
        condiciones.append('YEAR(v.fecha) = %s')
        parametros.append(int(anio))
    if mes:
        condiciones.append('MONTH(v.fecha) = %s')
        parametros.append(int(mes))
    if ciudad:
        condiciones.append('s.ciudad = %s')
        parametros.append(ciudad)
    if categoria:
        condiciones.append('c.nombre = %s')
        parametros.append(categoria)

    where_clause = ''
    if condiciones:
        where_clause = 'WHERE ' + ' AND '.join(condiciones)

    from_joins = '''
        FROM ventas v
        INNER JOIN productos p ON v.id_item = p.id
        INNER JOIN categorias c ON p.id_categoria = c.id
        INNER JOIN sedes s ON v.id_sede = s.id
    '''

    # Filtro adicional para operaciones completadas (insensible a mayúsculas/minúsculas)
    estado_comp = "LOWER(v.estado) LIKE 'completad%%'"
    estado_canc = "LOWER(v.estado) LIKE 'cancelad%%'"
    where_comp = (where_clause + f' AND {estado_comp}') if where_clause else f'WHERE {estado_comp}'

    conn = get_db_connection()
    with conn.cursor() as cursor:
        # 1. KPIs
        kpi_query = f'''
            SELECT
                COUNT(*) AS total_operaciones,
                SUM(CASE WHEN {estado_comp} THEN 1 ELSE 0 END) AS completadas,
                SUM(CASE WHEN {estado_canc} THEN 1 ELSE 0 END) AS canceladas,
                COALESCE(SUM(CASE WHEN {estado_comp} THEN v.unidades * v.precio_unitario ELSE 0 END), 0) AS total_ingresos,
                COALESCE(SUM(CASE WHEN {estado_comp} THEN v.unidades * v.costo_unitario ELSE 0 END), 0) AS total_costos
            {from_joins}
            {where_clause}
        '''
        cursor.execute(kpi_query, parametros)
        kpi = cursor.fetchone()

        total_ops = kpi['total_operaciones'] or 0
        completadas = int(kpi['completadas'] or 0)
        canceladas = int(kpi['canceladas'] or 0)
        ingresos = round(float(kpi['total_ingresos'] or 0), 2)
        costos = round(float(kpi['total_costos'] or 0), 2)
        margen_bruto = round(ingresos - costos, 2)
        porcentaje_margen = round((margen_bruto / ingresos * 100), 2) if ingresos > 0 else 0
        porcentaje_cancelaciones = round((canceladas / total_ops * 100), 2) if total_ops > 0 else 0

        # 2. Gráfico de barras: Ingresos por categoría
        cat_query = f'''
            SELECT c.nombre AS categoria, ROUND(SUM(v.unidades * v.precio_unitario), 2) AS total
            {from_joins}
            {where_comp}
            GROUP BY c.nombre
            ORDER BY total DESC
        '''
        cursor.execute(cat_query, parametros)
        cat_rows = cursor.fetchall()
        por_categoria = {
            'labels': [r['categoria'] for r in cat_rows],
            'data': [float(r['total']) for r in cat_rows]
        }

        # 3. Gráfico circular/dona: Distribución por estado
        estado_query = f'''
            SELECT v.estado, COUNT(*) AS cantidad
            {from_joins}
            {where_clause}
            GROUP BY v.estado
        '''
        cursor.execute(estado_query, parametros)
        estado_rows = cursor.fetchall()
        por_estado = {
            'labels': [r['estado'] for r in estado_rows],
            'data': [int(r['cantidad']) for r in estado_rows]
        }

        # 4. Gráfico de líneas: Evolución mensual
        linea_query = f'''
            SELECT MONTH(v.fecha) AS mes, ROUND(SUM(v.unidades * v.precio_unitario), 2) AS total
            {from_joins}
            {where_comp}
            GROUP BY MONTH(v.fecha)
            ORDER BY mes
        '''
        cursor.execute(linea_query, parametros)
        linea_rows = cursor.fetchall()
        nombres_meses = ['', 'Ene', 'Feb', 'Mar', 'Abr', 'May', 'Jun', 'Jul', 'Ago', 'Sep', 'Oct', 'Nov', 'Dic']
        ventas_por_mes = {r['mes']: float(r['total']) for r in linea_rows}
        evolucion_mensual = {
            'labels': [nombres_meses[m] for m in range(1, 13)],
            'data': [ventas_por_mes.get(m, 0) for m in range(1, 13)]
        }

        # 5. Top 5 productos más solicitados
        top_query = f'''
            SELECT p.nombre AS producto, SUM(v.unidades) AS unidades
            {from_joins}
            {where_comp}
            GROUP BY p.nombre
            ORDER BY unidades DESC
            LIMIT 5
        '''
        cursor.execute(top_query, parametros)
        top_rows = cursor.fetchall()
        top_productos = {
            'labels': [r['producto'] for r in top_rows],
            'data': [int(r['unidades']) for r in top_rows]
        }

        # 6. Tabla de registros (limitado a los 1000 más recientes para carga rápida)
        tabla_query = f'''
            SELECT
                v.id,
                DATE_FORMAT(v.fecha, '%%Y-%%m-%%d') AS fecha,
                s.ciudad,
                c.nombre AS categoria,
                p.nombre AS producto,
                v.unidades AS cantidad,
                v.precio_unitario,
                ROUND(v.unidades * v.precio_unitario, 2) AS total_venta,
                v.estado
            {from_joins}
            {where_clause}
            ORDER BY v.fecha DESC
            LIMIT 1000
        '''
        cursor.execute(tabla_query, parametros)
        registros = cursor.fetchall()
        for r in registros:
            r['precio_unitario'] = float(r['precio_unitario'])
            r['total_venta'] = float(r['total_venta'])

    conn.close()

    return jsonify({
        'kpis': {
            'completadas': completadas,
            'ingresos': ingresos,
            'margen_bruto': margen_bruto,
            'porcentaje_margen': porcentaje_margen,
            'porcentaje_cancelaciones': porcentaje_cancelaciones
        },
        'por_categoria': por_categoria,
        'por_estado': por_estado,
        'evolucion_mensual': evolucion_mensual,
        'top_productos': top_productos,
        'registros': registros
    })

if __name__ == '__main__':
    app.run(debug=True)