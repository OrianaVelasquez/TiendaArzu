// Movimiento propio del inicio:
// 1. hilo de cuentas de la portada, 2. parallax de las fotos con el mouse,
// 3. "Elegidos por Arzú": composición editorial de piezas destacadas que
//    abre la ficha del producto con una transición compartida.

import { listarProductos, verProducto } from "./api.js";
import { abrirDetalle, cerrarDetalle } from "./detalle.js";
import { fotoProducto, etiquetaEstado } from "./piezas.js";
import { el, formatearPrecio, movimientoReducido, punteroFino } from "./utilidades.js";

const quieto = movimientoReducido();
const NS = "http://www.w3.org/2000/svg";

/* =========================================================================
   1. Hilo de cuentas
   El trazo se dibuja al entrar; las cuentas caen siguiendo el dibujo,
   después se deslizan despacio por el hilo y avanzan con el scroll.
   Cerca del cursor, las cuentas se agrandan un poco.
   ========================================================================= */
const portada = document.querySelector("[data-portada]");
const hilo = document.querySelector("[data-hilo]");

if (portada && hilo) {
  const trazo = hilo.querySelector(".hilo__trazo");
  const grupo = hilo.querySelector(".hilo__cuentas");
  const largo = trazo.getTotalLength();
  const colores = ["#49b976", "#e0a996", "#d8a47f", "#fbfbef", "#49b976", "#4a3b32", "#e0a996"];
  // Racimos de cuentas a lo largo del hilo (fracción inicial, cantidad)
  const racimos = [[0.03, 6], [0.3, 5], [0.55, 4], [0.8, 6]];
  const cuentas = [];
  let n = 0;
  racimos.forEach(([inicio, cantidad]) => {
    for (let k = 0; k < cantidad; k++) {
      const radio = 7 + ((n * 5) % 3) * 2.5;
      const c = document.createElementNS(NS, "circle");
      c.setAttribute("r", radio);
      c.setAttribute("fill", colores[n % colores.length]);
      c.setAttribute("class", "cuenta");
      grupo.append(c);
      cuentas.push({ c, radio, base: inicio * largo + k * (radio * 2 + 4), escala: 1 });
      n++;
    }
  });

  // El SVG se estira (preserveAspectRatio="none"); para que las cuentas sigan
  // siendo redondas se compensa la escala en cada cuenta.
  let sx = 1, sy = 1;
  const medirEscala = () => {
    const caja = hilo.getBoundingClientRect();
    sx = caja.width / 1440;
    sy = caja.height / 720;
  };
  medirEscala();

  let corrimiento = 0;
  let mouse = null;
  const ubicar = () => {
    cuentas.forEach((cuenta) => {
      const d = (((cuenta.base + corrimiento) % largo) + largo) % largo;
      const p = trazo.getPointAtLength(d);
      let objetivo = 1;
      if (mouse) {
        const dist = Math.hypot((p.x - mouse.x) * sx, (p.y - mouse.y) * sy);
        objetivo = dist < 90 ? 1 + (1 - dist / 90) * 0.6 : 1;
      }
      cuenta.escala += (objetivo - cuenta.escala) * 0.2;
      const e = cuenta.escala;
      cuenta.c.setAttribute("transform",
        `translate(${p.x.toFixed(1)} ${p.y.toFixed(1)}) scale(${(e / sx).toFixed(3)} ${(e / sy).toFixed(3)})`);
    });
  };
  ubicar();

  // Las cuentas caen en el orden en que se dibuja el hilo
  if (!quieto) {
    cuentas.forEach(({ c, base }) => {
      const t = (base % largo) / largo;
      c.style.animationDelay = `${Math.round(500 + t * 1700)}ms`;
      c.classList.add("cuenta--cae");
    });
  }

  if (!quieto) {
    let visible = true;
    new IntersectionObserver(([e]) => {
      visible = e.isIntersecting;
      if (visible) pedir();
    }).observe(portada);

    let ultimo = performance.now();
    let pedido = false;
    const paso = (ahora) => {
      pedido = false;
      const dt = Math.min(64, ahora - ultimo);
      ultimo = ahora;
      corrimiento += dt * 0.012;   // deriva lenta (~12 px/s)
      ubicar();
      if (visible && !document.hidden) pedir();
    };
    // El scroll empuja las cuentas por el hilo
    let scrollPrevio = window.scrollY;
    window.addEventListener("scroll", () => {
      const y = window.scrollY;
      corrimiento += (y - scrollPrevio) * 0.7;
      scrollPrevio = y;
    }, { passive: true });

    function pedir() {
      if (pedido) return;
      pedido = true;
      requestAnimationFrame(paso);
    }
    document.addEventListener("visibilitychange", () => { ultimo = performance.now(); if (!document.hidden) pedir(); });
    pedir();

    if (punteroFino()) {
      portada.addEventListener("pointermove", (e) => {
        const caja = hilo.getBoundingClientRect();
        mouse = { x: (e.clientX - caja.left) / sx, y: (e.clientY - caja.top) / sy };
      });
      portada.addEventListener("pointerleave", () => { mouse = null; });
    }
  }
  window.addEventListener("resize", () => { medirEscala(); ubicar(); });
}

/* =========================================================================
   2. Parallax de las fotos con el mouse
   ========================================================================= */
if (portada && punteroFino() && !quieto) {
  const fotos = portada.querySelectorAll(".foto-portada");
  let pedido = false;
  let ex = 0, ey = 0;
  portada.addEventListener("pointermove", (e) => {
    const caja = portada.getBoundingClientRect();
    ex = (e.clientX - caja.left) / caja.width - 0.5;
    ey = (e.clientY - caja.top) / caja.height - 0.5;
    if (pedido) return;
    pedido = true;
    requestAnimationFrame(() => {
      pedido = false;
      fotos.forEach((f) => {
        const prof = Number(f.dataset.prof) || 0;
        f.style.setProperty("--px", `${(ex * prof).toFixed(1)}px`);
        f.style.setProperty("--py", `${(ey * prof).toFixed(1)}px`);
      });
    });
  });
  portada.addEventListener("pointerleave", () => {
    fotos.forEach((f) => { f.style.setProperty("--px", "0px"); f.style.setProperty("--py", "0px"); });
  });
}

/* =========================================================================
   3. Elegidos por Arzú
   Qué productos: templates/contenido/elegidos.html (lista de _id, en orden).
   Si la lista está vacía se eligen productos reales con foto, primero los
   que tienen stock. Nunca se inventan datos: todo sale de GET /productos/.
   Composición según cuántas piezas haya (el CSS la arma con data-cantidad):
     0-1: la sección no se muestra   2: protagonista + una
     3: una grande y dos secundarias   4-6: escalonada
     más de 6: se muestran 6 y el enlace a toda la colección
   ========================================================================= */
const seccion = document.querySelector("[data-elegidos]");
const MINIMO = 2;
const MAXIMO = 6;

function leerIds(nodo) {
  try {
    const ids = JSON.parse(nodo.dataset.ids || "[]");
    return Array.isArray(ids) ? [...new Set(ids.map(String))] : [];
  } catch {
    return [];
  }
}

function elegirProductos(todos, ids) {
  const conFoto = todos.filter((p) => fotoProducto(p));
  if (ids.length) {
    const porId = new Map(conFoto.map((p) => [p._id, p]));
    return ids.map((id) => porId.get(id)).filter(Boolean).slice(0, MAXIMO);
  }
  const hay = (p) => (Number(p.stock) || 0) > 0;
  return [...conFoto].sort((a, b) => hay(b) - hay(a)).slice(0, MAXIMO);
}

function crearElegido(p, i) {
  return el("li", { class: "elegido", style: `--i:${i}` },
    el("a", {
      class: "elegido__enlace",
      href: `/productos-tienda?producto=${encodeURIComponent(p._id)}`,
      "data-id": p._id,
    },
      el("span", { class: "elegido__foto" },
        el("img", {
          src: fotoProducto(p), alt: "", width: "1080", height: "1350",
          loading: "lazy", decoding: "async", draggable: "false",
        })),
      el("span", { class: "elegido__info" },
        el("h3", { class: "elegido__nombre" }, p.nombre || "Sin nombre"),
        el("span", { class: "elegido__precio precio" }, formatearPrecio(p.precio)),
        etiquetaEstado(p, "estado elegido__estado"),
      ),
    ),
  );
}

if (seccion) iniciarElegidos();

async function iniciarElegidos() {
  const lista = seccion.querySelector("[data-lista-elegidos]");
  const pie = seccion.querySelector("[data-pie-elegidos]");
  const enlacePortada = document.querySelector("[data-enlace-elegidos]");

  let todos;
  try {
    todos = await listarProductos();
  } catch {
    todos = [];
  }
  const productos = elegirProductos(todos, leerIds(seccion));

  if (productos.length < MINIMO) {
    // Sin piezas para mostrar: el enlace de la portada lleva al catálogo
    if (enlacePortada) enlacePortada.href = "/productos-tienda";
    abrirDesdeUrl(todos);
    return;
  }

  lista.dataset.cantidad = String(productos.length);
  lista.replaceChildren(...productos.map(crearElegido));
  pie.hidden = todos.length <= productos.length;
  seccion.hidden = false;

  lista.addEventListener("click", (e) => {
    const enlace = e.target.closest(".elegido__enlace");
    if (!enlace || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
    const producto = productos.find((p) => p._id === enlace.dataset.id);
    if (!producto) return;
    e.preventDefault();
    abrirProducto(producto, { origen: enlace.querySelector(".elegido__foto"), agregarHistorial: true });
  });

  abrirDesdeUrl(todos);
}

/* ---------- Ficha del producto + historial (atrás cierra la ficha) ---------- */
const dialogo = document.querySelector("[data-detalle]");
let entradaPropia = false;
let cerradoPorHistorial = false;

function escribirProducto(id, agregar) {
  const url = new URL(location.href);
  if (id) url.searchParams.set("producto", id);
  else url.searchParams.delete("producto");
  url.hash = "";
  if (agregar) history.pushState({ producto: id }, "", url);
  else history.replaceState(history.state, "", url);
}

function abrirProducto(producto, { origen = null, agregarHistorial = false } = {}) {
  if (agregarHistorial) {
    escribirProducto(producto._id, true);
    entradaPropia = true;
  }
  const opciones = {
    cerrar: () => {
      if (cerradoPorHistorial) { cerradoPorHistorial = false; return; }
      if (entradaPropia) history.back();
      else if (new URLSearchParams(location.search).get("producto")) escribirProducto("", false);
      entradaPropia = false;
    },
  };

  // Transición compartida: la foto de la galería "viaja" hasta la ficha
  if (origen && !quieto && document.startViewTransition) {
    origen.style.viewTransitionName = "pieza-elegida";
    dialogo.dataset.transicion = "true";
    let destinoFoto = null;
    const t = document.startViewTransition(() => {
      origen.style.viewTransitionName = "";
      abrirDetalle(producto, opciones);
      destinoFoto = dialogo.querySelector(".detalle__foto");
      if (destinoFoto) destinoFoto.style.viewTransitionName = "pieza-elegida";
    });
    // data-transicion sigue activo hasta cerrar: si se quitara antes, la
    // animación propia de la ficha volvería a empezar.
    t.finished.finally(() => {
      if (destinoFoto) destinoFoto.style.viewTransitionName = "";
    });
    dialogo.addEventListener("close", () => { dialogo.dataset.transicion = "false"; }, { once: true });
    return;
  }
  abrirDetalle(producto, opciones);
}

async function abrirPorId(id, todos) {
  let producto = todos.find((p) => p._id === id);
  if (!producto) {
    try { producto = await verProducto(id); } catch { escribirProducto("", false); return; }
  }
  abrirProducto(producto);
}

let listaParaUrl = [];
function abrirDesdeUrl(todos) {
  listaParaUrl = todos;
  const id = new URLSearchParams(location.search).get("producto");
  if (id) abrirPorId(id, todos);
}

window.addEventListener("popstate", () => {
  const id = new URLSearchParams(location.search).get("producto");
  if (id) abrirPorId(id, listaParaUrl);
  else if (dialogo?.open) {
    entradaPropia = false;
    cerradoPorHistorial = true;
    cerrarDetalle();
  }
});
