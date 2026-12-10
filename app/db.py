from datetime import date, datetime

from sqlalchemy import (Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text,
                        create_engine)
from sqlalchemy.orm import (DeclarativeBase, Mapped, mapped_column, relationship,
                            sessionmaker)

from . import config
from .config import CATEGORIA_NOMBRE, DATABASE_URL, SUBCATEGORIAS

engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False}
                       if DATABASE_URL.startswith("sqlite") else {})
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class Producto(Base):
    __tablename__ = "productos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nombre: Mapped[str] = mapped_column(String(160))
    slug: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    descripcion: Mapped[str] = mapped_column(Text, default="")
    resumen: Mapped[str] = mapped_column(String(250), default="")    # descripción corta (tarjeta y arriba de la ficha)
    detalles: Mapped[str] = mapped_column(Text, default="")          # "Clave: valor" por renglón (sabor, presentación…)
    categoria: Mapped[str] = mapped_column(String(20), index=True)
    subcategoria: Mapped[str] = mapped_column(String(20), default="", index=True)
    condicion: Mapped[str] = mapped_column(String(10), default="usado", index=True)
    talla: Mapped[str] = mapped_column(String(30), default="")
    marca: Mapped[str] = mapped_column(String(60), default="")
    precio: Mapped[int] = mapped_column(Integer)
    precio_antes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    costo: Mapped[int | None] = mapped_column(Integer, nullable=True)
    origen: Mapped[str] = mapped_column(String(10), default="propio")
    vendedor: Mapped[str] = mapped_column(String(120), default="")  # consignación
    creado_por: Mapped[str] = mapped_column(String(60), default="")  # admin / quién lo mandó por WhatsApp
    destacado: Mapped[bool] = mapped_column(Boolean, default=False)
    apartado: Mapped[bool] = mapped_column(Boolean, default=False)  # sin piezas libres: todas en pedidos
    piezas: Mapped[int] = mapped_column(Integer, default=1)    # piezas compradas (inventario total)
    rinde: Mapped[int] = mapped_column(Integer, default=1)     # piezas fabricadas con los insumos de su receta (10 vasos, 1 gelatina grande)
    vendidas: Mapped[int] = mapped_column(Integer, default=0)  # cache: suma de ventas
    apartadas: Mapped[int] = mapped_column(Integer, default=0)  # cache: en pedidos nuevos/confirmados
    visible: Mapped[bool] = mapped_column(Boolean, default=True)
    vendido: Mapped[bool] = mapped_column(Boolean, default=False)
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    fotos: Mapped[list["Foto"]] = relationship(
        back_populates="producto", cascade="all, delete-orphan", order_by="Foto.orden")

    @property
    def sku(self) -> str:
        return f"{config.SKU_PREFIJO}-{self.id:04d}"

    @property
    def categoria_nombre(self) -> str:
        return CATEGORIA_NOMBRE.get(self.categoria, self.categoria)

    @property
    def subcategoria_nombre(self) -> str:
        return dict(SUBCATEGORIAS.get(self.categoria, [])).get(self.subcategoria, "")

    @property
    def foto(self) -> str | None:
        return self.fotos[0].url if self.fotos else None

    @property
    def se_prepara(self) -> bool:
        """Se hace al pedir (gelatinas): sin piezas contadas; lleva anticipación y ocupa cupo del día."""
        return config.se_prepara(self.categoria)

    @property
    def disponibles(self) -> int:
        if self.se_prepara:  # se hace al pedir: no hay piezas contadas (el cupo es por día)
            return 999
        return max((self.piezas or 0) - (self.vendidas or 0) - (self.apartadas or 0), 0)

    @property
    def en_existencia(self) -> int:
        """Piezas que aún no se venden (incluye apartadas)."""
        return max((self.piezas or 0) - (self.vendidas or 0), 0)

    @property
    def detalles_lista(self) -> list[tuple[str, str]]:
        filas = []
        for linea in (self.detalles or "").splitlines():
            if ":" in linea:
                k, v = linea.split(":", 1)
                if k.strip() and v.strip():
                    filas.append((k.strip(), v.strip()))
        return filas

    @property
    def margen(self) -> int | None:
        return None if self.costo is None else self.precio - self.costo

    @property
    def margen_pct(self) -> int | None:
        if self.costo is None or not self.costo:
            return None
        return round(100 * (self.precio - self.costo) / self.costo)

    @property
    def invertido(self) -> int:
        """Lo que pagaste por todas las piezas (consignación = 0)."""
        if self.origen == "consigna" or self.costo is None:
            return 0
        return self.costo * (self.piezas or 0)

    @property
    def descuento_pct(self) -> int:
        if self.precio_antes and self.precio_antes > self.precio:
            return round(100 * (self.precio_antes - self.precio) / self.precio_antes)
        return 0


class Foto(Base):
    __tablename__ = "fotos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    producto_id: Mapped[int] = mapped_column(ForeignKey("productos.id", ondelete="CASCADE"))
    archivo: Mapped[str] = mapped_column(String(255))
    orden: Mapped[int] = mapped_column(Integer, default=0)

    producto: Mapped[Producto] = relationship(back_populates="fotos")

    @property
    def url(self) -> str:
        if self.archivo.startswith(("/", "http")):
            return self.archivo
        return f"/media/{self.archivo}"


class Venta(Base):
    """Una venta (en web al entregar un pedido, o en persona). Guarda el costo de ese momento."""
    __tablename__ = "ventas"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    producto_id: Mapped[int | None] = mapped_column(ForeignKey("productos.id", ondelete="SET NULL"),
                                                    nullable=True, index=True)
    pedido_id: Mapped[int | None] = mapped_column(ForeignKey("pedidos.id", ondelete="SET NULL"),
                                                  nullable=True, index=True)
    nombre: Mapped[str] = mapped_column(String(160))
    sku: Mapped[str] = mapped_column(String(20))
    cantidad: Mapped[int] = mapped_column(Integer, default=1)
    precio_unitario: Mapped[int] = mapped_column(Integer)
    costo_unitario: Mapped[int | None] = mapped_column(Integer, nullable=True)
    origen_producto: Mapped[str] = mapped_column(String(10), default="propio")  # propio | consigna
    canal: Mapped[str] = mapped_column(String(10), default="tienda")  # web | tienda
    nota: Mapped[str] = mapped_column(String(250), default="")
    fecha: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    # Devolución: renglón con cantidad NEGATIVA que apunta a la venta original
    devolucion_de: Mapped[int | None] = mapped_column(ForeignKey("ventas.id", ondelete="CASCADE"),
                                                      nullable=True, index=True)

    producto: Mapped["Producto | None"] = relationship()
    devoluciones: Mapped[list["Venta"]] = relationship(cascade="all, delete-orphan", single_parent=True)

    @property
    def es_devolucion(self) -> bool:
        return self.cantidad < 0

    @property
    def devueltas(self) -> int:
        return -sum(d.cantidad for d in self.devoluciones)

    @property
    def devolvibles(self) -> int:
        return 0 if self.es_devolucion else self.cantidad - self.devueltas

    @property
    def total(self) -> int:
        return self.precio_unitario * self.cantidad

    @property
    def ganancia(self) -> int | None:
        if self.costo_unitario is None or self.origen_producto == "consigna":
            return None
        return (self.precio_unitario - self.costo_unitario) * self.cantidad




CATEGORIAS_GASTO = [
    ("insumos", "Insumos e ingredientes"),
    ("empaque", "Empaque y envíos"),
    ("publicidad", "Publicidad"),
    ("servidor", "Servidor y dominio"),
    ("software", "Software y licencias"),
    ("transporte", "Transporte y viáticos"),
    ("fotos", "Fotos y producción"),
    ("otros", "Otros"),
]


UNIDADES_INSUMO = [("litro", "litros"), ("ml", "ml"), ("kg", "kg"), ("g", "gramos"), ("pieza", "piezas"),
                   ("paquete", "paquetes"), ("sobre", "sobres"), ("caja", "cajas")]


class Insumo(Base):
    """Ingrediente o material para preparar (leche, grenetina, crema, vasos…). Se compra por cantidad y costo;
    lo que se usa se descuenta y cuesta al costo promedio de lo comprado (ver app/insumos.py)."""
    __tablename__ = "insumos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nombre: Mapped[str] = mapped_column(String(120))
    unidad: Mapped[str] = mapped_column(String(12), default="pieza")
    existencia: Mapped[float] = mapped_column(Float, default=0)       # en su unidad
    costo_promedio: Mapped[float] = mapped_column(Float, default=0)   # pesos por unidad
    minimo: Mapped[float] = mapped_column(Float, default=0)           # avisar cuando quede esto o menos
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    movimientos: Mapped[list["MovimientoInsumo"]] = relationship(back_populates="insumo", cascade="all, delete-orphan",
                                                                 order_by="MovimientoInsumo.fecha")

    @property
    def unidad_nombre(self) -> str:
        return dict(UNIDADES_INSUMO).get(self.unidad, self.unidad)

    @property
    def valor(self) -> float:
        return max(self.existencia or 0, 0) * (self.costo_promedio or 0)

    @property
    def bajo(self) -> bool:
        return (self.existencia or 0) <= (self.minimo or 0)


class RecetaInsumo(Base):
    """Lo que lleva UNA pieza de un producto que se prepara: insumo, cantidad y la unidad en que se mide
    (puede ser distinta a la del insumo: 250 ml de leche cuando la leche se compra por litro)."""
    __tablename__ = "recetas_insumo"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    producto_id: Mapped[int] = mapped_column(ForeignKey("productos.id"), index=True)
    insumo_id: Mapped[int] = mapped_column(ForeignKey("insumos.id"), index=True)
    cantidad: Mapped[float] = mapped_column(Float, default=0)
    unidad: Mapped[str] = mapped_column(String(12), default="")
    insumo: Mapped["Insumo"] = relationship()


class MovimientoInsumo(Base):
    """Compra (+), uso (−, en un pedido o general) o ajuste de inventario de un insumo."""
    __tablename__ = "movimientos_insumo"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    insumo_id: Mapped[int] = mapped_column(ForeignKey("insumos.id"), index=True)
    tipo: Mapped[str] = mapped_column(String(10), default="compra")   # compra | uso | ajuste
    cantidad: Mapped[float] = mapped_column(Float, default=0)          # compra y uso: positiva; ajuste: + o − (lo contado menos lo que decía)
    costo: Mapped[float] = mapped_column(Float, default=0)             # compra: lo pagado; uso: cantidad × costo promedio
    pedido_id: Mapped[int | None] = mapped_column(ForeignKey("pedidos.id"), nullable=True, index=True)
    nota: Mapped[str] = mapped_column(String(200), default="")
    quien: Mapped[str] = mapped_column(String(60), default="")
    fecha: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)
    insumo: Mapped["Insumo"] = relationship(back_populates="movimientos")
    pedido: Mapped["Pedido | None"] = relationship()


class Gasto(Base):
    """Gasto de operación (no mercancía): servidor, licencias, pasajes… Cuenta como inversión."""
    __tablename__ = "gastos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    concepto: Mapped[str] = mapped_column(String(160))
    categoria: Mapped[str] = mapped_column(String(20), default="otros", index=True)
    monto: Mapped[int] = mapped_column(Integer)
    fecha: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)
    nota: Mapped[str] = mapped_column(String(250), default="")
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    @property
    def categoria_nombre(self) -> str:
        return dict(CATEGORIAS_GASTO).get(self.categoria, self.categoria)


class Usuario(Base):
    __tablename__ = "usuarios"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nombre: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    telefono: Mapped[str] = mapped_column(String(20), default="")
    password: Mapped[str] = mapped_column(String(200))
    rol: Mapped[str] = mapped_column(String(10), default="cliente")  # cliente | admin
    municipio: Mapped[str] = mapped_column(String(60), default="")
    direccion: Mapped[str] = mapped_column(String(250), default="")
    referencias: Mapped[str] = mapped_column(String(250), default="")
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    @property
    def es_admin(self) -> bool:
        return self.rol == "admin"

    @property
    def primer_nombre(self) -> str:
        return (self.nombre or "").split(" ")[0]


METODOS_PAGO = [("efectivo", "Efectivo"), ("transferencia", "Transferencia"), ("deposito", "Depósito"), ("mercadopago", "Mercado Pago"),
                ("otro", "Otro")]

ESTADOS_PEDIDO = [("nuevo", "Nuevo"), ("confirmado", "Confirmado"), ("entregado", "Entregado"),
                  ("cancelado", "Cancelado")]


class Pedido(Base):
    __tablename__ = "pedidos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    usuario_id: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    estado: Mapped[str] = mapped_column(String(12), default="nuevo", index=True)
    nombre: Mapped[str] = mapped_column(String(120))
    telefono: Mapped[str] = mapped_column(String(20))
    municipio: Mapped[str] = mapped_column(String(60))
    direccion: Mapped[str] = mapped_column(String(250))
    referencias: Mapped[str] = mapped_column(String(250), default="")
    notas: Mapped[str] = mapped_column(Text, default="")
    subtotal: Mapped[int] = mapped_column(Integer, default=0)
    envio: Mapped[int] = mapped_column(Integer, default=0)
    total: Mapped[int] = mapped_column(Integer, default=0)
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    # Pago (lo registra el admin a mano)
    pagado: Mapped[bool] = mapped_column(Boolean, default=False)
    metodo_pago: Mapped[str] = mapped_column(String(20), default="")
    monto_pagado: Mapped[int] = mapped_column(Integer, default=0)
    fecha_pago: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    nota_pago: Mapped[str] = mapped_column(String(250), default="")
    # Bajo pedido: fecha en que el cliente quiere su pedido
    fecha_entrega: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    # Acceso al pedido sin cuenta (enlace privado) y pago en línea
    token: Mapped[str] = mapped_column(String(40), default="", index=True)
    pago_estado: Mapped[str] = mapped_column(String(12), default="")   # "" | pendiente | aprobado | rechazado | vencido
    expira_en: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # apartado sin pagar vence
    mp_preferencia_id: Mapped[str] = mapped_column(String(80), default="")
    mp_pago_id: Mapped[str] = mapped_column(String(40), default="")
    # De dónde llegó el cliente (app/origen.py): canal facebook|instagram|tiktok|google|whatsapp|ia|directo...
    # ("" = pedido anterior a dic 2026, sin dato); medio organico|pagado; fuente y campaña según utm o referer
    origen_canal: Mapped[str] = mapped_column(String(20), default="", index=True)
    origen_fuente: Mapped[str] = mapped_column(String(80), default="")
    origen_medio: Mapped[str] = mapped_column(String(20), default="")
    origen_campana: Mapped[str] = mapped_column(String(80), default="")

    usuario: Mapped[Usuario | None] = relationship()
    items: Mapped[list["PedidoItem"]] = relationship(back_populates="pedido", cascade="all, delete-orphan")

    @property
    def folio(self) -> str:
        return f"P-{self.id:05d}"

    @property
    def estado_nombre(self) -> str:
        return dict(ESTADOS_PEDIDO).get(self.estado, self.estado)

    @property
    def metodo_nombre(self) -> str:
        return dict(METODOS_PAGO).get(self.metodo_pago, self.metodo_pago)

    @property
    def por_cobrar(self) -> bool:
        return not self.pagado and self.estado in ("confirmado", "entregado")


class PedidoItem(Base):
    __tablename__ = "pedido_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    pedido_id: Mapped[int] = mapped_column(ForeignKey("pedidos.id", ondelete="CASCADE"))
    producto_id: Mapped[int | None] = mapped_column(ForeignKey("productos.id", ondelete="SET NULL"), nullable=True)
    nombre: Mapped[str] = mapped_column(String(160))
    sku: Mapped[str] = mapped_column(String(20))
    precio: Mapped[int] = mapped_column(Integer)
    foto: Mapped[str] = mapped_column(String(300), default="")
    talla: Mapped[str] = mapped_column(String(30), default="")
    cantidad: Mapped[int] = mapped_column(Integer, default=1)

    @property
    def total(self) -> int:
        return self.precio * (self.cantidad or 1)

    pedido: Mapped[Pedido] = relationship(back_populates="items")
    producto: Mapped[Producto | None] = relationship()


class Ajuste(Base):
    """Ajustes de la tienda (clave → valor) que se capturan en Admin › Configuración: IDs de Google y Meta,
    tokens, preguntas de Menciones en IA, etc. Lo guardado aquí manda sobre el .env."""
    __tablename__ = "ajustes"

    clave: Mapped[str] = mapped_column(String(60), primary_key=True)
    valor: Mapped[str] = mapped_column(Text, default="")


class ClicWhatsapp(Base):
    """Admin › Métricas: cada clic a un botón de WhatsApp de la tienda. Muchos clientes preguntan por
    WhatsApp antes de pedir, así que es una conversión tan importante como el pedido (ver rb.js)."""
    __tablename__ = "clics_whatsapp"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    fecha: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, index=True)
    ubicacion: Mapped[str] = mapped_column(String(20), default="sitio")  # producto | flotante | pie | pedido | sitio
    producto_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    sku: Mapped[str] = mapped_column(String(40), default="")
    nombre: Mapped[str] = mapped_column(String(200), default="")
    ruta: Mapped[str] = mapped_column(String(200), default="")
    origen_canal: Mapped[str] = mapped_column(String(20), default="")
    origen_fuente: Mapped[str] = mapped_column(String(80), default="")  # p. ej. "ChatGPT" si llegó desde una IA


class ClarityDia(Base):
    """Admin › Métricas: foto diaria de Microsoft Clarity. Su API solo da los últimos 3 días, así que
    se guarda un resumen por día para poder ver 7, 30 y 90 días (ver app/clarity.py)."""
    __tablename__ = "clarity_dias"

    fecha: Mapped[str] = mapped_column(String(10), primary_key=True)  # AAAA-MM-DD (día que cubre)
    datos: Mapped[str] = mapped_column(Text, default="{}")            # JSON con el resumen
    crudo: Mapped[str] = mapped_column(Text, default="")              # respuesta original de Clarity
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class MencionIA(Base):
    """Admin › Métricas › Menciones en IA (GEO): cada semana, por pregunta y por asistente, si la
    respuesta menciona a la tienda y si la enlaza (ver app/geo.py)."""
    __tablename__ = "menciones_ia"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    semana: Mapped[str] = mapped_column(String(10), index=True)      # lunes de la semana, AAAA-MM-DD
    pregunta: Mapped[str] = mapped_column(String(300), default="")
    ia: Mapped[str] = mapped_column(String(20), default="")          # chatgpt | perplexity | gemini | google
    mencionado: Mapped[bool] = mapped_column(Boolean, default=False)
    enlazado: Mapped[bool] = mapped_column(Boolean, default=False)
    respuesta: Mapped[str] = mapped_column(Text, default="")
    fuentes: Mapped[str] = mapped_column(Text, default="")           # JSON: lista de enlaces que citó
    error: Mapped[str] = mapped_column(String(300), default="")
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


def init_db() -> None:
    Base.metadata.create_all(engine)
    _agregar_columnas_faltantes()


def _agregar_columnas_faltantes() -> None:
    """Mini-migración: agrega columnas nuevas a tablas existentes (solo ADD COLUMN)."""
    from sqlalchemy import inspect, text
    insp = inspect(engine)
    with engine.begin() as con:
        for tabla in Base.metadata.sorted_tables:
            if not insp.has_table(tabla.name):
                continue
            existentes = {c["name"] for c in insp.get_columns(tabla.name)}
            for col in tabla.columns:
                if col.name in existentes:
                    continue
                tipo = col.type.compile(engine.dialect)
                default = col.default.arg if col.default is not None and not callable(col.default.arg) else None
                sql_default = ""
                if isinstance(default, bool):
                    sql_default = f" DEFAULT {int(default)}" if engine.dialect.name == "sqlite" else f" DEFAULT {str(default).lower()}"
                elif isinstance(default, (int, str)):
                    sql_default = f" DEFAULT {default!r}" if isinstance(default, str) else f" DEFAULT {default}"
                con.execute(text(f'ALTER TABLE {tabla.name} ADD COLUMN {col.name} {tipo}{sql_default}'))


ESTADOS_PUBLICACION = [("borrador", "Por aprobar"), ("programada", "Programadas"),
                       ("publicada", "Publicadas"), ("descartada", "Descartadas")]


class Publicacion(Base):
    """Admin → Marketing: una publicación de Facebook. La IA o la campaña la dejan en borrador
    y solo se publica cuando un admin la aprueba viendo la imagen final, el texto y los hashtags."""
    __tablename__ = "publicaciones"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tipo: Mapped[str] = mapped_column(String(20), default="producto")   # producto | campana
    titulo: Mapped[str] = mapped_column(String(120), default="")        # solo para el admin
    texto: Mapped[str] = mapped_column(Text, default="")
    hashtags: Mapped[str] = mapped_column(String(400), default="")
    imagen: Mapped[str] = mapped_column(String(160), default="")        # en MEDIA_DIR/marketing
    # Para rehacer la imagen de una campaña sin volver a escribirla
    encabezado: Mapped[str] = mapped_column(String(160), default="")
    subtitulo: Mapped[str] = mapped_column(String(200), default="")
    productos: Mapped[str] = mapped_column(String(200), default="")     # ids "3,8,12"
    # Conceptos con escena de IA: lo necesario para recomponer la imagen sin pagar otra escena
    destacado: Mapped[str] = mapped_column(String(160), default="")     # parte del encabezado en dorado
    llamada: Mapped[str] = mapped_column(String(80), default="")        # etiqueta dorada del pie
    texto_arriba: Mapped[bool] = mapped_column(Boolean, default=True)
    escena: Mapped[str] = mapped_column(Text, default="")               # descripcion de la escena (para la IA)
    escena_archivo: Mapped[str] = mapped_column(String(160), default="")  # escena sin texto, en marketing/
    indicacion: Mapped[str] = mapped_column(Text, default="")           # ultima indicacion del admin a la IA
    trabajando: Mapped[bool] = mapped_column(Boolean, default=False)    # la IA la esta rehaciendo
    error_ia: Mapped[str] = mapped_column(String(300), default="")
    estado: Mapped[str] = mapped_column(String(12), default="borrador", index=True)
    orden: Mapped[int] = mapped_column(Integer, default=0)
    # Fecha que propone el sistema (o que el admin arrastra en el calendario) mientras está por
    # aprobar. Al aprobar con "Programar" se vuelve programada_para.
    propuesta_para: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    programada_para: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    publicada_en: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    fb_post_id: Mapped[str] = mapped_column(String(80), default="")
    # Instagram (copiado de ReyBasar, dic 2026): su propio texto (sin enlaces, que ahí no se abren) y más hashtags
    texto_ig: Mapped[str] = mapped_column(Text, default="")
    hashtags_ig: Mapped[str] = mapped_column(String(600), default="")
    redes: Mapped[str] = mapped_column(String(10), default="fb,ig")      # dónde se publica
    ig_post_id: Mapped[str] = mapped_column(String(80), default="")
    ig_permalink: Mapped[str] = mapped_column(String(300), default="")
    error: Mapped[str] = mapped_column(String(400), default="")
    aprobada_por: Mapped[str] = mapped_column(String(60), default="")
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    @property
    def imagen_url(self) -> str:
        return f"/media/marketing/{self.imagen}" if self.imagen else ""

    @property
    def en_fb(self) -> bool:
        return "fb" in (self.redes or "fb")

    @property
    def en_ig(self) -> bool:
        return "ig" in (self.redes or "")

    @property
    def texto_instagram(self) -> str:
        """El de Instagram; si no hay, el de Facebook sin los renglones con enlace."""
        import re
        if (self.texto_ig or "").strip():
            return self.texto_ig.strip()
        dominio = re.escape((config.DOMINIO or "").replace("www.", "")) or "eternaprimavera"
        enlace = re.compile(rf"https?://|(www\.)?{dominio}", re.I)
        t = "\n".join(r for r in (self.texto or "").splitlines() if not enlace.search(r)).strip()
        t = re.sub(r"\n{3,}", "\n\n", t)
        return (t + "\n\nPide en el link de la bio 👆").strip()

    @property
    def hashtags_instagram(self) -> str:
        return (self.hashtags_ig or "").strip() or ((self.hashtags or "").strip() + " #GelatinasDecoradas "
                                                    "#GelatinasArtisticas #MesaDeDulces #Cuernavaca #Morelos").strip()

    @property
    def caption_ig(self) -> str:
        """Lo que se manda a Instagram: texto y hashtags (máximo 2,200 caracteres)."""
        tags = self.hashtags_instagram
        return (self.texto_instagram + ("\n\n" + tags if tags else "")).strip()[:2200]

    @property
    def pendientes(self) -> list[str]:
        """Redes elegidas donde todavía no se publica."""
        redes = self.redes or "fb"
        return [r for r, hecho in (("fb", self.fb_post_id), ("ig", self.ig_post_id)) if r in redes and not hecho]

    @property
    def ig_url(self) -> str:
        return self.ig_permalink or ""

    @property
    def ids_productos(self) -> list[int]:
        return [int(x) for x in self.productos.split(",") if x.strip().isdigit()]

    @property
    def mensaje(self) -> str:
        """Lo que se manda a Facebook: el texto y, al final, los hashtags. Los enlaces a la tienda van
        siempre con https:// para que Facebook los haga clicables (sin el, a veces no lo hace)."""
        import re
        dominio = re.escape(config.SITIO_URL.split("://", 1)[-1].strip("/").removeprefix("www."))
        texto = re.sub(rf"(?<![/\w.@])(?:www\.)?{dominio}(?=[/\s.,;:!?)]|$)", config.SITIO_URL.rstrip("/"),
                       self.texto.strip())
        return (texto + ("\n\n" + self.hashtags.strip() if self.hashtags.strip() else "")).strip()

    @property
    def fecha(self) -> datetime | None:
        """La fecha que se ve en el calendario, según el estado."""
        return {"borrador": self.propuesta_para, "programada": self.programada_para,
                "publicada": self.publicada_en}.get(self.estado)

    @property
    def fb_url(self) -> str:
        return f"https://www.facebook.com/{self.fb_post_id}" if self.fb_post_id else ""

