"""Agregación y paginación en MySQL, sin cargar ventanas para sumarlas en Python."""

from datetime import timedelta

from sqlalchemy import case, func, literal, select, text
from sqlalchemy.orm import aliased

from app.core.config import settings
from app.core.tiempo import ahora_lima
from app.models.camara import Camara
from app.models.procesamiento import Procesamiento
from app.models.resultado_deteccion import ResultadoDeteccion
from app.models.umbral_concentracion import UmbralConcentracion
from app.models.zona import Zona


def base_ventanas(f):
    r, p = ResultadoDeteccion, Procesamiento
    consulta = select(
        r.id_resultado, p.id_zona, p.id_camara, p.id_procesamiento, p.tipo_fuente,
        r.periodo_inicio, r.periodo_fin, r.fecha_registro, r.cantidad_peatones,
        r.promedio_presentes, r.max_presentes, r.segundos_observados,
    ).join(p, p.id_procesamiento == r.id_procesamiento).where(
        r.periodo_inicio >= f.desde, r.periodo_inicio < f.hasta,
    )
    for nombre in ('id_zona', 'id_camara', 'id_procesamiento', 'tipo_fuente'):
        valor = getattr(f, nombre)
        if valor is not None:
            consulta = consulta.where(getattr(p, nombre) == valor)
    return consulta.subquery()


def periodo(inicio, tipo):
    formato = {'minuto': '%Y-%m-%d %H:%i:00', 'hora': '%Y-%m-%d %H:00:00',
               'dia': '%Y-%m-%d 00:00:00'}[tipo]
    return func.str_to_date(func.date_format(inicio, formato), '%Y-%m-%d %H:%i:%s')


def agrupar(base, claves):
    c = base.c
    ventana_medida = (c.promedio_presentes.is_not(None) & c.max_presentes.is_not(None)
                      & (c.segundos_observados > 0))
    return select(
        *claves,
        func.count().label('cantidad_ventanas'),
        func.sum(c.cantidad_peatones).label('suma_identificadores'),
        func.count(case((ventana_medida, 1))).label('ventanas_con_ocupacion'),
        func.count(func.distinct(c.id_camara)).label('camaras_distintas'),
        func.count(c.id_camara).label('con_camara'),
        func.count(func.distinct(c.id_procesamiento)).label('procesamientos_distintos'),
        func.count(func.distinct(c.tipo_fuente)).label('fuentes_distintas'),
        func.min(c.periodo_inicio).label('primera_ventana_inicio'),
        func.max(c.periodo_fin).label('ultima_ventana_fin'),
        func.max(c.fecha_registro).label('ultima_recepcion'),
        func.sum(case((ventana_medida, c.promedio_presentes * c.segundos_observados))).label('personas_segundo'),
        func.sum(case((ventana_medida, c.segundos_observados))).label('segundos'),
        func.max(case((ventana_medida, c.max_presentes))).label('pico'),
    ).group_by(*claves).subquery()


def mediciones(agregado, tipo=None, *, incluir_mediciones_parciales=False):
    a = agregado.c
    estado = case(
        (a.ventanas_con_ocupacion == 0, 'sin_datos'),
        ((a.camaras_distintas != 1) | (a.con_camara != a.cantidad_ventanas) |
         (a.fuentes_distintas != 1), 'fuentes_sin_consolidar'),
        (a.procesamientos_distintos != 1, 'ejecuciones_sin_consolidar'),
        (a.ventanas_con_ocupacion != a.cantidad_ventanas, 'datos_incompletos'),
        else_='disponible',
    )
    promedio = func.round(a.personas_segundo / func.nullif(a.segundos, 0), 4)
    completo = (estado == 'disponible') & (a.segundos > 0)
    mostrar_medicion = completo
    if incluir_mediciones_parciales:
        mostrar_medicion = completo | ((estado == 'datos_incompletos') & (a.segundos > 0))
    nivel = case(
        (promedio >= func.coalesce(UmbralConcentracion.umbral_alto, 30), 'alto'),
        (promedio >= func.coalesce(UmbralConcentracion.umbral_medio, 10), 'medio'),
        else_='bajo',
    )
    nombres = ('id_zona', 'id_camara', 'id_procesamiento', 'tipo_fuente',
               'periodo_inicio', 'dia_semana', 'hora', 'cantidad_ventanas',
               'suma_identificadores', 'ventanas_con_ocupacion', 'camaras_distintas',
               'procesamientos_distintos', 'primera_ventana_inicio', 'ultima_ventana_fin', 'ultima_recepcion')
    columnas = [a[n] for n in nombres if n in a]
    if tipo:
        intervalo = text('INTERVAL 1 HOUR' if tipo == 'hora' else 'INTERVAL 1 DAY')
        fin_periodo = func.date_add(a.periodo_inicio, intervalo)
        columnas.append(fin_periodo.label('periodo_fin'))
        columnas.append((fin_periodo <= ahora_lima()).label('periodo_cerrado'))
    return select(
        *columnas, Zona.nombre.label('nombre_zona'),
        case((mostrar_medicion, promedio), else_=None).label('promedio_presentes'),
        case((mostrar_medicion, a.pico), else_=None).label('max_presentes'),
        case((mostrar_medicion, a.segundos), else_=None).label('segundos_observados'),
        case((completo, nivel), else_=None).label('nivel_ocupacion'),
        estado.label('estado_ocupacion'),
    ).join(Zona, Zona.id_zona == a.id_zona).outerjoin(
        UmbralConcentracion, UmbralConcentracion.id_zona == a.id_zona,
    )


def series(f):
    b = base_ventanas(f)
    claves = [b.c.id_zona, b.c.id_camara, b.c.id_procesamiento, b.c.tipo_fuente,
              periodo(b.c.periodo_inicio, f.periodo).label('periodo_inicio')]
    return mediciones(agrupar(b, claves), f.periodo, incluir_mediciones_parciales=True)


def ventanas_recientes(db, f, limite):
    b = base_ventanas(f).c
    consulta = select(
        b.id_resultado, b.id_zona, Zona.nombre.label('nombre_zona'),
        b.id_camara, b.id_procesamiento, b.tipo_fuente, b.periodo_inicio, b.periodo_fin,
        b.promedio_presentes, b.max_presentes, b.segundos_observados,
    ).join(Zona, Zona.id_zona == b.id_zona).order_by(
        b.periodo_inicio.desc(), b.id_resultado.desc(),
    ).limit(limite + 1)
    filas = db.execute(consulta).mappings().all()
    return dict(datos=list(reversed(filas[:limite])), limite=limite, tiene_mas=len(filas) > limite)


def _ventanas_con_ocupacion_por_zona(f):
    b = base_ventanas(f).c
    return select(b).where(
        b.id_camara.is_not(None), b.promedio_presentes.is_not(None), b.segundos_observados > 0,
    )


def _fin_minuto(inicio):
    return func.date_add(inicio, text('INTERVAL 1 MINUTE'))


def ventanas_que_cruzan_minuto(db, f):
    ventanas = _ventanas_con_ocupacion_por_zona(f).subquery()
    b = ventanas.c
    return db.scalar(select(func.count()).select_from(ventanas).where(
        b.periodo_fin > _fin_minuto(periodo(b.periodo_inicio, 'minuto')),
    ))


def ocupacion_zonas(f, agrupacion, *, solo_cerradas=False):
    b = _ventanas_con_ocupacion_por_zona(f).subquery().c
    inicio = literal(f.desde) if agrupacion is None else periodo(b.periodo_inicio, agrupacion)
    claves = (b.id_zona, b.id_camara) if agrupacion is None else (b.id_zona, b.id_camara, inicio)
    camaras = select(
        b.id_zona, inicio.label('periodo_inicio'),
        (func.sum(b.promedio_presentes * b.segundos_observados) / func.sum(b.segundos_observados)).label('promedio'),
        func.max(b.max_presentes).label('max_presentes'),
        func.max(b.periodo_fin).label('ultima_medicion'),
    )
    if solo_cerradas:
        camaras = camaras.where(b.periodo_fin <= f.hasta)
    if agrupacion == 'minuto':
        camaras = camaras.where(b.periodo_fin <= _fin_minuto(inicio))
    camaras = camaras.group_by(*claves).subquery()
    c = camaras.c
    return select(
        c.id_zona, Zona.nombre.label('nombre_zona'), c.periodo_inicio,
        func.round(func.avg(c.promedio), 4).label('promedio_presentes'),
        func.count().label('camaras_con_medicion'),
        func.max(c.max_presentes).label('max_presentes'),
        func.max(c.ultima_medicion).label('ultima_medicion'),
    ).join(Zona, Zona.id_zona == c.id_zona).group_by(c.id_zona, Zona.nombre, c.periodo_inicio)


def indicadores_transmisiones(db, f, limite):
    b = base_ventanas(f).c
    inicio = periodo(b.periodo_inicio, f.periodo)
    conteos_por_periodo = select(
        b.id_zona, inicio.label('periodo_inicio'),
        func.sum(b.cantidad_peatones).label('total_peatones'),
        func.round(func.avg(b.cantidad_peatones), 2).label('promedio_peatones'),
        func.max(b.cantidad_peatones).label('max_peatones'),
    ).group_by(b.id_zona, inicio).subquery()
    ocupacion_por_periodo = ocupacion_zonas(f, f.periodo).subquery()
    conteos = conteos_por_periodo.c
    ocupacion = ocupacion_por_periodo.c
    promedio = ocupacion.promedio_presentes
    nivel = case(
        (promedio.is_(None), None),
        (promedio >= func.coalesce(UmbralConcentracion.umbral_alto, 30), 'alto'),
        (promedio >= func.coalesce(UmbralConcentracion.umbral_medio, 10), 'medio'),
        else_='bajo',
    )
    intervalo = text('INTERVAL 1 HOUR' if f.periodo == 'hora' else 'INTERVAL 1 DAY')
    consulta = select(
        *conteos, literal(f.periodo).label('periodo_tipo'),
        func.date_add(conteos.periodo_inicio, intervalo).label('periodo_fin'),
        promedio, ocupacion.max_presentes, nivel.label('nivel_ocupacion'),
        case((promedio.is_not(None), 'disponible'), else_='sin_datos').label('estado_ocupacion'),
    ).select_from(conteos_por_periodo).outerjoin(
        ocupacion_por_periodo,
        (ocupacion.id_zona == conteos.id_zona) & (ocupacion.periodo_inicio == conteos.periodo_inicio),
    ).outerjoin(UmbralConcentracion, UmbralConcentracion.id_zona == conteos.id_zona)
    return db.execute(consulta.order_by(conteos.periodo_inicio).limit(limite)).mappings().all()


def patrones_zona(db, f):
    c = ocupacion_zonas(f, 'hora').subquery().c
    dia = func.weekday(c.periodo_inicio)
    hora = func.hour(c.periodo_inicio)
    promedio = func.avg(c.promedio_presentes)
    medio = func.coalesce(UmbralConcentracion.umbral_medio, 10)
    alto = func.coalesce(UmbralConcentracion.umbral_alto, 30)
    nivel = case((promedio >= alto, 'alto'), (promedio >= medio, 'medio'), else_='bajo')
    consulta = select(
        dia.label('dia_semana'), hora.label('hora'), func.round(promedio, 4).label('promedio_presentes'),
        nivel.label('nivel_ocupacion'),
    ).outerjoin(UmbralConcentracion, UmbralConcentracion.id_zona == c.id_zona).group_by(
        c.id_zona, dia, hora, UmbralConcentracion.umbral_medio, UmbralConcentracion.umbral_alto,
    )
    return db.execute(consulta).mappings().all()


def comparativas(f):
    b = base_ventanas(f)
    return mediciones(agrupar(b, [b.c.id_zona]))


def patrones(f):
    b = base_ventanas(f)
    return mediciones(agrupar(b, [b.c.id_zona,
        func.weekday(b.c.periodo_inicio).label('dia_semana'),
        func.hour(b.c.periodo_inicio).label('hora')]))


def distribucion(f):
    b = series(f).subquery()
    return select(b.c.id_zona, b.c.nombre_zona, b.c.nivel_ocupacion,
                  b.c.estado_ocupacion, func.count().label('cantidad_periodos')).group_by(
        b.c.id_zona, b.c.nombre_zona, b.c.nivel_ocupacion, b.c.estado_ocupacion)


def paginar(db, consulta, orden, limite, desplazamiento):
    subconsulta = consulta.subquery()
    total = db.scalar(select(func.count()).select_from(subconsulta))
    columnas = [subconsulta.c[n[1:]].desc() if n.startswith('-') else subconsulta.c[n] for n in orden]
    filas = db.execute(select(subconsulta).order_by(*columnas)
                       .limit(limite).offset(desplazamiento)).mappings().all()
    return dict(total=total, limite=limite, desplazamiento=desplazamiento,
                tiene_mas=desplazamiento + len(filas) < total, datos=filas)


def _muestra_reciente(ultima_muestra, ahora):
    return ultima_muestra >= ahora - timedelta(seconds=settings.MOTOR_MUESTRA_VIGENCIA_SEG)


def resumen(db, f):
    ahora = ahora_lima()
    b = base_ventanas(f).c
    datos = dict(db.execute(select(
        func.count().label('cantidad_ventanas'),
        func.coalesce(func.sum(b.cantidad_peatones), 0).label('suma_identificadores'),
        func.count(b.promedio_presentes).label('ventanas_con_ocupacion'),
        func.count(func.distinct(b.id_zona)).label('zonas_con_resultados'),
        func.count(func.distinct(b.id_camara)).label('camaras_con_resultados'),
        func.count(func.distinct(b.id_procesamiento)).label('procesamientos_con_resultados'),
        func.max(b.periodo_fin).label('ultima_ventana_fin'),
        func.max(b.fecha_registro).label('ultima_recepcion'),
    )).mappings().one())
    camaras = select(Camara.id_camara, Camara.estado)
    zonas = select(Zona.id_zona, Zona.estado)
    procesos = select(Procesamiento.estado, Procesamiento.tipo_fuente, Procesamiento.id_camara,
                       Procesamiento.ultima_actividad, Procesamiento.ultima_muestra)
    if f.id_zona is not None:
        camaras = camaras.where(Camara.id_zona == f.id_zona)
        zonas = zonas.where(Zona.id_zona == f.id_zona)
        procesos = procesos.where(Procesamiento.id_zona == f.id_zona)
    if f.id_camara is not None:
        camaras = camaras.where(Camara.id_camara == f.id_camara)
        zonas = zonas.where(Zona.id_zona == select(Camara.id_zona).where(
            Camara.id_camara == f.id_camara).scalar_subquery())
        procesos = procesos.where(Procesamiento.id_camara == f.id_camara)
    for nombre in ('id_procesamiento', 'tipo_fuente'):
        if getattr(f, nombre) is not None:
            procesos = procesos.where(getattr(Procesamiento, nombre) == getattr(f, nombre))
    c, z, p = camaras.subquery().c, zonas.subquery().c, procesos.subquery().c
    datos.update(db.execute(select(
        func.count().label('camaras_registradas'),
        func.coalesce(func.sum(case((c.estado == 'activa', 1), else_=0)), 0).label('camaras_habilitadas'),
    )).mappings().one())
    datos['zonas_activas'] = db.scalar(select(func.count()).where(z.estado == 'activa'))
    camaras_habilitadas = select(c.id_camara).where(c.estado == 'activa')
    reportando = (
        (p.estado == 'procesando') & (p.tipo_fuente == 'stream')
        & p.id_camara.in_(camaras_habilitadas) & p.ultima_actividad.is_not(None)
        & _muestra_reciente(p.ultima_muestra, ahora)
    )
    datos.update(db.execute(select(
        func.coalesce(func.sum(case((p.estado == 'procesando', 1), else_=0)), 0).label('procesamientos_en_curso'),
        func.coalesce(func.sum(case(((p.estado == 'pendiente') & (p.tipo_fuente == 'video'), 1), else_=0)), 0).label('videos_pendientes'),
        func.coalesce(func.sum(case((reportando, 1), else_=0)), 0).label('transmisiones_reportando'),
    )).mappings().one())
    return datos


def estado_camaras(id_zona, id_camara, ahora):
    p = select(
        Procesamiento.id_camara, Procesamiento.id_procesamiento,
        Procesamiento.estado, Procesamiento.codigo_error, Procesamiento.ultima_actividad,
        Procesamiento.ultima_muestra, Procesamiento.fps_procesamiento,
        Procesamiento.retraso_seg,
        func.row_number().over(partition_by=Procesamiento.id_camara,
                               order_by=Procesamiento.id_procesamiento.desc()).label('posicion'),
    ).where(Procesamiento.tipo_fuente == 'stream').subquery()
    transmisiones = p
    p = transmisiones.c
    desde = (ahora - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    ejecucion_medida = aliased(Procesamiento)
    ultima_medicion_id = (
        select(ResultadoDeteccion.id_resultado)
        .join(ejecucion_medida, ejecucion_medida.id_procesamiento == ResultadoDeteccion.id_procesamiento)
        .where(
            ejecucion_medida.id_camara == Camara.id_camara,
            ejecucion_medida.tipo_fuente == 'stream',
            ResultadoDeteccion.periodo_inicio >= desde,
            ResultadoDeteccion.periodo_inicio <= ahora,
            ResultadoDeteccion.promedio_presentes.is_not(None),
        )
        .order_by(ResultadoDeteccion.periodo_fin.desc(), ResultadoDeteccion.id_resultado.desc())
        .limit(1)
        .correlate(Camara)
        .scalar_subquery()
    )
    medicion = aliased(ResultadoDeteccion)
    estado = case(
        (Camara.estado != 'activa', 'deshabilitada'),
        (p.id_procesamiento.is_(None), 'sin_transmision'),
        ((p.estado == 'procesando') & p.ultima_actividad.is_(None), 'sin_actividad'),
        ((p.estado == 'procesando') & p.ultima_muestra.is_(None), 'conectando'),
        ((p.estado == 'procesando') & _muestra_reciente(p.ultima_muestra, ahora), 'reportando'),
        (p.estado == 'procesando', 'sin_senal'),
        ((p.estado == 'error') & (p.codigo_error == 'sin_senal'), 'sin_senal'),
        (p.estado == 'error', 'interrumpida'), else_='finalizada',
    )
    consulta = select(
        Camara.id_camara, Camara.id_zona, Camara.nombre.label('nombre_camara'),
        Zona.nombre.label('nombre_zona'), Camara.estado.label('estado_configuracion'),
        estado.label('estado_operativo'), p.id_procesamiento, p.ultima_actividad,
        p.ultima_muestra, medicion.periodo_fin.label('ultima_medicion'),
        medicion.periodo_inicio.label('inicio_ultima_medicion'),
        medicion.promedio_presentes.label('promedio_ultima_medicion'),
        p.fps_procesamiento, p.retraso_seg.label('edad_imagen_seg'),
        func.greatest(0, func.timestampdiff(text('SECOND'), p.ultima_actividad, ahora)).label('segundos_sin_actividad'),
    ).join(Zona, Zona.id_zona == Camara.id_zona).outerjoin(
        transmisiones, (p.id_camara == Camara.id_camara) & (p.posicion == 1)
    ).outerjoin(medicion, medicion.id_resultado == ultima_medicion_id)
    if id_zona is not None:
        consulta = consulta.where(Camara.id_zona == id_zona)
    if id_camara is not None:
        consulta = consulta.where(Camara.id_camara == id_camara)
    return consulta
