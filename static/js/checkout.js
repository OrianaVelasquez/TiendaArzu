// Finalizar compra (checkout como invitado).
// - El resumen (precios, subtotal, envío, total) lo calcula el servidor.
// - Los datos personales no se guardan en el navegador: sólo viajan al confirmar.
// - Doble clic o reintento: se manda la misma clave (Idempotency-Key) y el
//   servidor devuelve el pedido ya creado, sin reservar stock dos veces.

import { resumenCheckout, confirmarCheckout } from "./api.js";
import { leerCarrito, guardarCarrito, vaciarCarrito, cantidadTotal, alCambiarCarrito } from "./carrito-estado.js";
import { el, formatearPrecio, nombreColor, colorValido, movimientoReducido } from "./utilidades.js";
import { sinFoto } from "./piezas.js";

const $ = (s) => document.querySelector(s);
const nodos = {
  cuerpo: $("[data-cuerpo]"),
  vacio: $("[data-vacio]"),
  listo: $("[data-listo]"),
  resumen: $("[data-resumen]"),
  lineas: $("[data-lineas]"),
  cuenta: $("[data-resumen-cuenta]"),
  totalCorto: $("[data-resumen-total-corto]"),
  subtotal: $("[data-subtotal]"),
  envio: $("[data-envio]"),
  total: $("[data-total]"),
  envioNota: $("[data-envio-nota]"),
  problemas: $("[data-problemas]"),
  form: $("[data-form]"),
  errorGeneral: $("[data-error-general]"),
  metodos: $("[data-metodos]"),
  errorMetodo: $("[data-error-metodo]"),
  zona: $("[data-zona]"),
  domicilio: $("[data-domicilio]"),
  circunvalacion: $("[data-circunvalacion]"),
  retiro: $("[data-retiro]"),
  avisoCosto: $("[data-aviso-costo]"),
  totalFinal: $("[data-total-final]"),
  totalAclaracion: $("[data-total-aclaracion]"),
  confirmar: $("[data-confirmar]"),
  confirmarTexto: $("[data-confirmar-texto]"),
};
const campo = (id) => document.getElementById(id);

let resumen = null;          // última respuesta del servidor
let pedidoResumen = 0;       // descarta respuestas viejas si llegan desordenadas
let enviando = false;
let terminado = false;
let guardandoPropio = false;   // el resumen actualiza el carrito: no volver a pedirlo

/* ---------------------------------------------------------------------------
   Productos del carrito (sólo lo que el servidor necesita)
   --------------------------------------------------------------------------- */
function itemsDelCarrito() {
  return leerCarrito().map((i) => ({
    producto_id: i.producto_id, variante_id: i.variante_id || null, cantidad: i.cantidad, color: i.color ?? null,
  }));
}

const metodoElegido = () => nodos.form.elements.metodo.value || null;

/* ---------------------------------------------------------------------------
   Resumen
   --------------------------------------------------------------------------- */
function lineaResumen(linea, { cargando = false } = {}) {
  const problema = linea.disponible === false;
  const alerta = {
    no_existe: "Ya no está en la tienda.",
    sin_stock: "Se quedó sin stock.",
    stock_insuficiente: `Quedan ${linea.stock}. Ajustá la cantidad.`,
    color: "Ese color ya no está disponible. Elegí otro o quitalo del carrito.",
    elegir_color: "Falta elegir el color.",
    sin_colores: "Esta pieza ya no tiene colores para elegir.",
  }[linea.motivo];
  const nombreDelColor = linea.variante?.nombre || (linea.color ? nombreColor(linea.color) : "");
  return el("li", { class: `linea${problema ? " linea--problema" : ""}${cargando ? " linea--cargando" : ""}` },
    el("div", { class: "linea__foto" },
      linea.foto ? el("img", { src: linea.foto, alt: "", loading: "lazy" }) : sinFoto(linea)),
    el("div", { class: "linea__datos" },
      el("p", { class: "linea__nombre" }, linea.nombre || "Producto"),
      el("p", { class: "linea__detalle" },
        linea.color && colorValido(linea.color)
          ? el("span", { class: "linea__color" }, el("span", { style: `--c:${linea.color}`, "aria-hidden": "true" }), nombreDelColor)
          : null,
        el("span", {}, `${linea.cantidad} × ${linea.precio_unitario != null ? formatearPrecio(linea.precio_unitario) : "—"}`)),
    ),
    el("p", { class: "linea__subtotal precio" }, linea.subtotal != null ? formatearPrecio(linea.subtotal) : "—"),
    alerta ? el("p", { class: "linea__alerta" }, alerta) : null,
  );
}

function textoEnvio(envio) {
  if (!envio || envio.estado === "sin_elegir") return "Elegí la entrega";
  if (envio.estado === "sin_costo") return "Sin costo";
  if (envio.estado === "a_cotizar") return "A cotizar";
  return formatearPrecio(envio.costo);
}

// Sin costo de envío conocido no hay total: nunca se muestra un total que
// sume un envío que todavía no existe.
function textoTotal(r) {
  if (r.total != null) return formatearPrecio(r.total);
  if (r.envio?.estado === "a_cotizar") return "A confirmar";
  return "—";
}

function pintarResumen() {
  const carrito = leerCarrito();
  const n = cantidadTotal(carrito);
  nodos.cuenta.textContent = `${n} ${n === 1 ? "pieza" : "piezas"}`;

  if (!resumen) {
    // Mientras responde el servidor: lo que hay en el carrito, marcado como provisorio
    nodos.lineas.replaceChildren(...carrito.map((i) => lineaResumen({
      ...i, precio_unitario: i.precio, subtotal: i.precio * i.cantidad,
    }, { cargando: true })));
    return;
  }

  nodos.lineas.replaceChildren(...resumen.items.map((l) => lineaResumen(l)));
  nodos.subtotal.textContent = formatearPrecio(resumen.subtotal);
  nodos.envio.textContent = textoEnvio(resumen.envio);
  nodos.total.textContent = textoTotal(resumen);
  nodos.totalFinal.textContent = textoTotal(resumen);
  nodos.totalCorto.textContent = resumen.total != null
    ? formatearPrecio(resumen.total)
    : resumen.envio?.estado === "a_cotizar" ? "Total a confirmar" : `${formatearPrecio(resumen.subtotal)} en productos`;

  const estadoEnvio = resumen.envio?.estado;
  const aCotizar = estadoEnvio === "a_cotizar";
  nodos.avisoCosto.hidden = !aCotizar;
  nodos.envioNota.hidden = !aCotizar;
  nodos.envioNota.textContent = aCotizar ? "El envío se cotiza aparte: te confirmamos el costo y el total por correo antes del pago." : "";
  nodos.totalAclaracion.textContent = aCotizar
    ? `${formatearPrecio(resumen.subtotal)} en productos. El envío se cotiza y te confirmamos el total por correo.`
    : estadoEnvio === "sin_costo" ? "Retiro sin costo de envío."
    : estadoEnvio === "tarifa_fija" ? `Incluye ${formatearPrecio(resumen.envio.costo)} del envío en moto.` : "";

  if (resumen.listo) {
    nodos.problemas.hidden = true;
    nodos.problemas.replaceChildren();
  } else {
    nodos.problemas.hidden = false;
    nodos.problemas.replaceChildren(
      el("strong", {}, "Revisá tu carrito antes de confirmar:"),
      el("ul", {}, resumen.problemas.map((p) => el("li", {}, p))),
      el("a", { href: "/carrito" }, "Ir al carrito para ajustarlo"),
    );
  }
}

// Actualiza el carrito guardado con los datos reales (precio, nombre, foto, stock).
// Las líneas van en el mismo orden que el carrito. Un color sólo se completa
// cuando el servidor lo identificó (carritos anteriores); nunca se cambia por otro.
function actualizarCarritoLocal() {
  if (!resumen) return;
  const carrito = leerCarrito();
  if (resumen.items.length !== carrito.length) return;
  let cambio = false;
  carrito.forEach((item, i) => {
    const l = resumen.items[i];
    if (!l || l.producto_id !== item.producto_id || !l.nombre) return;
    const datos = { precio: l.precio_unitario, nombre: l.nombre, foto: l.foto };
    if (l.stock != null) datos.stock = l.stock;
    if (l.variante && l.variante_id && (!item.variante_id || item.variante_id === l.variante_id)) {
      Object.assign(datos, { variante_id: l.variante_id, variante: { nombre: l.variante.nombre, hex: l.variante.hex }, color: l.variante.hex });
    }
    for (const [k, v] of Object.entries(datos)) {
      if (JSON.stringify(item[k]) !== JSON.stringify(v)) { item[k] = v; cambio = true; }
    }
  });
  if (!cambio) return;
  guardandoPropio = true;
  guardarCarrito(carrito);
  guardandoPropio = false;
}

async function cargarResumen() {
  const items = itemsDelCarrito();
  if (!items.length) return;
  const turno = ++pedidoResumen;
  try {
    const datos = await resumenCheckout(items, metodoElegido());
    if (turno !== pedidoResumen) return;
    resumen = datos;
    pintarResumen();
    actualizarCarritoLocal();
  } catch (error) {
    if (turno !== pedidoResumen) return;
    resumen = null;
    pintarResumen();
    nodos.problemas.hidden = false;
    nodos.problemas.replaceChildren(el("strong", {}, "No pudimos confirmar precios y stock. "), error.message);
  }
}

/* ---------------------------------------------------------------------------
   Método de entrega
   --------------------------------------------------------------------------- */
function mostrarMetodo() {
  const metodo = metodoElegido();
  const moto = metodo === "moto";
  const otra = metodo === "otra_localidad";
  nodos.zona.hidden = !otra;
  nodos.domicilio.hidden = !(moto || otra);
  nodos.circunvalacion.hidden = !moto;
  nodos.retiro.hidden = metodo !== "retiro";
  // El aviso de "a cotizar" lo decide el resumen del servidor (la moto puede
  // tener costo fijo o no); mientras tanto, solo para otra localidad.
  nodos.avisoCosto.hidden = !(otra || (moto && resumen?.envio?.metodo === "moto" && resumen.envio.estado === "a_cotizar"));
  if (metodo) {
    nodos.metodos.removeAttribute("aria-invalid");
    nodos.errorMetodo.textContent = "";
  }
}

/* ---------------------------------------------------------------------------
   Validación (la misma que aplica el servidor)
   --------------------------------------------------------------------------- */
const CP_VALIDO = /^(\d{4}|[A-Z]\d{4}[A-Z]{3})$/;
const normalizarCP = (v) => v.replace(/[\s-]/g, "").toUpperCase();
const limpio = (v) => v.replace(/\s+/g, " ").trim();
const digitos = (v) => v.replace(/\D/g, "");

const REGLAS = {
  nombre: (v) => (limpio(v).length < 2 || limpio(v).split(" ").length < 2) && "Escribí tu nombre y apellido.",
  email: (v) => !/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(v.trim()) && "Escribí un email válido, por ejemplo nombre@gmail.com.",
  telefono: (v) => (digitos(v).length < 8 || digitos(v).length > 15) && "Escribí un teléfono con código de área, por ejemplo 351 234 5678.",
  // Opcional: solo se controla si se escribió algo
  dni: (v) => digitos(v).length > 0 && (digitos(v).length < 7 || digitos(v).length > 8) && "El DNI debe tener 7 u 8 números.",
  codigo_postal: (v) => !CP_VALIDO.test(normalizarCP(v)) && "Escribí un código postal válido, por ejemplo 5000 o X5000ABC.",
  provincia: (v) => !v && "Elegí tu provincia.",
  localidad: (v) => limpio(v).length < 2 && "Escribí tu localidad.",
  calle: (v) => limpio(v).length < 2 && "Escribí la calle.",
  numero: (v) => !limpio(v) && "Escribí el número (o S/N).",
};

function camposActivos() {
  const metodo = metodoElegido();
  const lista = ["nombre", "email", "telefono", "dni"];
  if (metodo === "otra_localidad") lista.push("codigo_postal", "provincia", "localidad");
  if (metodo === "otra_localidad" || metodo === "moto") lista.push("calle", "numero");
  return lista;
}

function marcar(id, mensaje) {
  const input = campo(id);
  const error = campo(`${id}-error`);
  if (!input || !error) return;
  error.textContent = mensaje || "";
  if (mensaje) input.setAttribute("aria-invalid", "true");
  else input.removeAttribute("aria-invalid");
}

function validarCampo(id) {
  const mensaje = REGLAS[id]?.(campo(id).value) || "";
  marcar(id, mensaje);
  return !mensaje;
}

// Moto: quien compra declara que su domicilio está dentro de Circunvalación
function validarCircunvalacion() {
  const casilla = campo("dentro_circunvalacion");
  const falta = metodoElegido() === "moto" && !casilla.checked;
  marcar("dentro_circunvalacion", falta ? "Confirmá que tu domicilio está dentro de Circunvalación." : "");
  return !falta;
}

function validarTodo() {
  let primero = null;
  for (const id of camposActivos()) {
    if (!validarCampo(id) && !primero) primero = campo(id);
  }
  if (!metodoElegido()) {
    nodos.metodos.setAttribute("aria-invalid", "true");
    nodos.errorMetodo.textContent = "Elegí cómo querés recibir tu pedido.";
    if (!primero) primero = nodos.form.elements.metodo[0];
  } else if (!validarCircunvalacion() && !primero) {
    primero = campo("dentro_circunvalacion");
  }
  if (primero) primero.focus();
  return !primero;
}

// Errores 422 del servidor → al lado de cada campo
function marcarErroresServidor(detalle) {
  if (!Array.isArray(detalle)) return false;
  let alguno = false;
  for (const e of detalle) {
    const id = e.loc?.[e.loc.length - 1];
    const mensaje = REGLAS[id]?.("") || String(e.msg || "").replace(/^Value error, /, "");
    if (campo(`${id}-error`)) { marcar(id, mensaje); alguno = true; }
  }
  return alguno;
}

/* ---------------------------------------------------------------------------
   Confirmar
   --------------------------------------------------------------------------- */
let claveIntento = null;
let firmaIntento = "";
function claveParaPedido(items) {
  // La clave depende sólo de los productos: si se corta la conexión y la
  // persona corrige un dato y reintenta, no se crea un segundo pedido.
  const firma = JSON.stringify(items);
  if (!claveIntento || firma !== firmaIntento) {
    claveIntento = crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
    firmaIntento = firma;
  }
  return claveIntento;
}

function armarPedido() {
  const f = nodos.form.elements;
  const metodo = metodoElegido();
  const entrega = { metodo };
  if (metodo === "moto" || metodo === "otra_localidad") {
    entrega.direccion = {
      calle: limpio(f.calle.value),
      numero: limpio(f.numero.value),
      piso: limpio(f.piso.value) || null,
      departamento: limpio(f.departamento.value) || null,
      referencias: limpio(f.referencias.value) || null,
    };
    if (metodo === "otra_localidad") {
      Object.assign(entrega.direccion, {
        codigo_postal: normalizarCP(f.codigo_postal.value),
        provincia: f.provincia.value,
        localidad: limpio(f.localidad.value),
      });
    } else {
      entrega.dentro_circunvalacion = f.dentro_circunvalacion.checked;
    }
  }
  return {
    nombre: limpio(f.nombre.value),
    email: f.email.value.trim(),
    telefono: f.telefono.value.trim(),
    dni: digitos(f.dni.value) || null,
    items: itemsDelCarrito(),
    entrega,
    notas: f.notas.value.trim() || null,
    // Solo para detectar un cambio de precio: el servidor nunca los usa como importe
    subtotal_esperado: resumen?.subtotal ?? null,
    total_esperado: resumen?.total ?? null,
  };
}

function ocupado(si) {
  enviando = si;
  nodos.confirmar.disabled = si;
  nodos.confirmar.dataset.cargando = String(si);
  nodos.confirmarTexto.textContent = si ? "Confirmando…" : "Confirmar pedido";
}

// Mensaje junto al botón de confirmar (donde está la persona al tocarlo)
function errorGeneral(texto, { carrito = false } = {}) {
  nodos.errorGeneral.replaceChildren();
  if (!texto) return;
  nodos.errorGeneral.append(el("p", {}, texto));
  if (carrito) nodos.errorGeneral.append(el("a", { href: "/carrito" }, "Ajustar el carrito"));
  nodos.errorGeneral.focus();
}

const problemasTexto = () => (resumen?.problemas || []).join(" ");

nodos.form.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (enviando) return;
  errorGeneral("");
  if (!validarTodo()) return;

  ocupado(true);
  try {
    // Hace falta el resumen del servidor con el método elegido antes de confirmar
    if (!resumen || resumen.envio?.metodo !== metodoElegido()) await cargarResumen();
    if (!resumen) {
      errorGeneral("No pudimos confirmar precios y stock. Revisá tu conexión y probá de nuevo.");
      return;
    }
    if (!resumen.listo) {
      errorGeneral(`No podemos confirmar todavía. ${problemasTexto()}`, { carrito: true });
      nodos.resumen.open = true;
      return;
    }

    const pedido = armarPedido();
    const respuesta = await confirmarCheckout(pedido, { clave: claveParaPedido(pedido.items) });
    terminado = true;
    claveIntento = null;
    vaciarCarrito();
    mostrarListo(respuesta);
  } catch (error) {
    if (error.estado === 409) {
      // Sin stock o cambió un precio: se muestra el resumen nuevo
      await cargarResumen();
      nodos.resumen.open = true;
      if (error.detalle?.codigo === "total_cambio") {
        errorGeneral(resumen?.total != null
          ? `Cambió el precio de algún producto. El total ahora es ${formatearPrecio(resumen.total)}: revisalo y volvé a confirmar.`
          : "Cambió el precio de algún producto. Revisá el resumen y volvé a confirmar.");
      } else {
        // Los avisos de color ya dicen qué hacer; los de stock, se completan
        const deColor = /color/i.test(error.message || "");
        errorGeneral(deColor ? error.message : `${error.message} Quitalo o ajustá la cantidad para seguir.`, { carrito: true });
      }
    } else if (error.estado === 404) {
      await cargarResumen();
      errorGeneral("Uno de los productos ya no existe en la tienda.", { carrito: true });
    } else if (error.estado === 422) {
      const enCampos = marcarErroresServidor(error.detalle);
      if (!enCampos) await cargarResumen();   // p. ej. falta elegir un color
      const texto = Array.isArray(error.detalle)
        ? String(error.detalle[0]?.msg || error.message).replace(/^Value error, /, "")
        : error.message;
      errorGeneral(enCampos ? "Revisá los datos marcados." : texto, { carrito: !enCampos && resumen?.listo === false });
    } else if (error.estado === 0) {
      errorGeneral("Se cortó la conexión. Probá de nuevo: si el pedido ya había llegado, no se va a duplicar.");
    } else {
      errorGeneral(`No pudimos confirmar el pedido. ${error.message}`);
    }
  } finally {
    if (!terminado) ocupado(false);
  }
});

function mostrarListo(respuesta) {
  nodos.cuerpo.hidden = true;
  $(".pago__volver").hidden = true;
  const metodo = respuesta.entrega?.metodo;
  const pendiente = respuesta.total_confirmado === false;
  let importes;
  if (pendiente) {
    importes = `Productos: ${formatearPrecio(respuesta.subtotal)}. Envío: a cotizar. Total: a confirmar.`;
  } else if (metodo === "retiro") {
    importes = `Total: ${formatearPrecio(respuesta.total)}, sin costo de envío.`;
  } else {
    importes = `Total: ${formatearPrecio(respuesta.total)} (${formatearPrecio(respuesta.subtotal)} de productos más ${formatearPrecio(respuesta.costo_envio)} de envío).`;
  }

  $("[data-listo-codigo]").textContent = respuesta.numero;
  // Sin repetir datos personales: si hubo un reintento, el pedido guardado es
  // el del primer envío y la pantalla no debe mostrar otros datos.
  $("[data-listo-texto]").textContent = "Guardá este número por cualquier consulta. Te mandamos el detalle por correo (si no lo ves, revisá la carpeta de spam).";
  $("[data-listo-pasos]").replaceChildren(
    el("li", {}, importes),
    el("li", {}, `Entrega: ${respuesta.entrega?.nombre || "a coordinar"}.`),
    el("li", {}, `Todavía no está confirmado el pago${pendiente ? " ni el costo de envío" : ""}.`),
    el("li", {}, `Te escribimos por correo con los datos para pagar${pendiente ? " y el costo del envío" : ""}${metodo === "retiro" ? ", y para coordinar el retiro" : ""}. No hagas ningún pago hasta recibir nuestras indicaciones.`),
  );
  nodos.listo.hidden = false;
  nodos.listo.focus({ preventScroll: true });
  window.scrollTo({ top: 0, behavior: movimientoReducido() ? "auto" : "smooth" });
}

/* ---------------------------------------------------------------------------
   Inicio
   --------------------------------------------------------------------------- */
function mostrarSegunCarrito() {
  if (terminado) return;
  const vacio = leerCarrito().length === 0;
  nodos.cuerpo.hidden = vacio;
  nodos.vacio.hidden = !vacio;
  return !vacio;
}

// Escritorio: resumen siempre abierto. Celular: plegado, con cantidad y total.
const escritorio = window.matchMedia("(min-width: 961px)");
function ajustarResumen() { nodos.resumen.open = escritorio.matches; }
escritorio.addEventListener("change", ajustarResumen);
nodos.resumen.querySelector("summary").addEventListener("click", (e) => {
  if (escritorio.matches) e.preventDefault();
});
ajustarResumen();

nodos.metodos.addEventListener("change", () => {
  mostrarMetodo();
  cargarResumen();
});

for (const id of Object.keys(REGLAS)) {
  const input = campo(id);
  // Se valida al salir del campo; si ya tenía error, también mientras se corrige
  input.addEventListener("blur", () => { if (input.value || input.hasAttribute("aria-invalid")) validarCampo(id); });
  input.addEventListener("input", () => { if (input.hasAttribute("aria-invalid")) validarCampo(id); });
}
campo("dentro_circunvalacion").addEventListener("change", () => {
  if (campo("dentro_circunvalacion").hasAttribute("aria-invalid")) validarCircunvalacion();
});

alCambiarCarrito(() => {
  if (terminado || guardandoPropio) return;
  resumen = null;
  if (mostrarSegunCarrito()) { pintarResumen(); cargarResumen(); }
});

if (mostrarSegunCarrito()) {
  mostrarMetodo();
  pintarResumen();
  cargarResumen();
}
