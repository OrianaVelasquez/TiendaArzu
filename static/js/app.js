// Comportamiento común a todas las páginas:
// cabecera, menú móvil, panel de categorías, contador del carrito,
// avisos, animación de "cuenta voladora" y movimiento ligado al scroll.

import { leerCarrito, cantidadTotal, alCambiarCarrito } from "./carrito-estado.js";
import { movimientoReducido, punteroFino, el } from "./utilidades.js";

const raiz = document.documentElement;

/* ---------- Cabecera: se compacta al bajar y se esconde mientras se baja ---------- */
const cabecera = document.querySelector("[data-cabecera]");
let ultimoY = window.scrollY;
let pendiente = false;

function actualizarCabecera() {
  pendiente = false;
  const y = window.scrollY;
  cabecera.dataset.compacta = String(y > 40);
  const menuAbierto = raiz.dataset.menuAbierto === "true";
  const bajando = y > ultimoY + 4;
  const subiendo = y < ultimoY - 4;
  if (!menuAbierto && bajando && y > 400) cabecera.dataset.oculta = "true";
  else if (subiendo || y < 400) cabecera.dataset.oculta = "false";
  if (bajando || subiendo) ultimoY = y;
}
window.addEventListener("scroll", () => {
  if (!pendiente) {
    pendiente = true;
    requestAnimationFrame(actualizarCabecera);
  }
}, { passive: true });
actualizarCabecera();
cabecera.addEventListener("focusin", () => { cabecera.dataset.oculta = "false"; });

/* ---------- Indicador de navegación: una cuenta que viaja entre enlaces ---------- */
const nav = document.querySelector("[data-nav]");
const cuenta = document.querySelector("[data-nav-cuenta]");
if (nav && cuenta) {
  const enlaces = [...nav.querySelectorAll(".nav__enlace")];
  const activo = enlaces.find((a) => a.getAttribute("aria-current") === "page");
  const ubicar = (enlace) => {
    if (!enlace) {
      cuenta.dataset.visible = "false";
      return;
    }
    const caja = enlace.getBoundingClientRect();
    const cajaNav = nav.getBoundingClientRect();
    cuenta.style.setProperty("--x", `${caja.left - cajaNav.left + caja.width / 2 - 3.6}px`);
    cuenta.dataset.visible = "true";
  };
  enlaces.forEach((a) => {
    a.addEventListener("pointerenter", () => ubicar(a));
    a.addEventListener("focus", () => ubicar(a));
  });
  nav.addEventListener("pointerleave", () => ubicar(activo));
  nav.addEventListener("focusout", (e) => { if (!nav.contains(e.relatedTarget)) ubicar(activo); });
  // Esperar a las fuentes para medir bien
  document.fonts?.ready.then(() => ubicar(activo));
  window.addEventListener("resize", () => ubicar(activo));
}

/* ---------- Panel de categorías ---------- */
const botonCats = document.querySelector("[data-abre-cats]");
const panelCats = document.querySelector("[data-panel-cats]");
let cerrarCatsTimer;

function abrirCats(abrir) {
  botonCats.setAttribute("aria-expanded", String(abrir));
  panelCats.dataset.abierto = String(abrir);
  panelCats.inert = !abrir;
}
if (botonCats && panelCats) {
  botonCats.addEventListener("click", () => abrirCats(botonCats.getAttribute("aria-expanded") !== "true"));
  const contenedor = botonCats.parentElement;
  if (punteroFino()) {
    contenedor.addEventListener("pointerenter", () => { clearTimeout(cerrarCatsTimer); abrirCats(true); });
    contenedor.addEventListener("pointerleave", () => { cerrarCatsTimer = setTimeout(() => abrirCats(false), 180); });
  }
  document.addEventListener("click", (e) => { if (!contenedor.contains(e.target)) abrirCats(false); });
  contenedor.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && panelCats.dataset.abierto === "true") {
      abrirCats(false);
      botonCats.focus();
    }
  });
  contenedor.addEventListener("focusout", (e) => { if (!contenedor.contains(e.relatedTarget)) abrirCats(false); });
}

/* ---------- Menú móvil ---------- */
const botonMenu = document.querySelector("[data-abre-menu]");
const menuMovil = document.querySelector("[data-menu-movil]");
const etiquetaMenu = document.querySelector("[data-menu-etiqueta]");

function abrirMenu(abrir) {
  botonMenu.setAttribute("aria-expanded", String(abrir));
  menuMovil.dataset.abierto = String(abrir);
  menuMovil.inert = !abrir;
  raiz.dataset.menuAbierto = String(abrir);
  raiz.style.overflow = abrir ? "hidden" : "";
  etiquetaMenu.textContent = abrir ? "Cerrar" : "Menú";
  if (abrir) {
    cabecera.dataset.oculta = "false";
    setTimeout(() => menuMovil.querySelector("a")?.focus({ preventScroll: true }), 300);
  }
}
if (botonMenu && menuMovil) {
  botonMenu.addEventListener("click", () => abrirMenu(botonMenu.getAttribute("aria-expanded") !== "true"));
  menuMovil.addEventListener("click", (e) => { if (e.target.closest("a")) abrirMenu(false); });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && menuMovil.dataset.abierto === "true") {
      abrirMenu(false);
      botonMenu.focus();
    }
  });
  window.matchMedia("(min-width: 961px)").addEventListener("change", (e) => { if (e.matches) abrirMenu(false); });
}

/* ---------- Contador del carrito ---------- */
const bolsa = document.querySelector("[data-bolsa]");
const contador = document.querySelector("[data-contador]");

function pintarContador(carrito = leerCarrito()) {
  const total = cantidadTotal(carrito);
  contador.textContent = total > 99 ? "99+" : String(total);
  contador.dataset.vacio = String(total === 0);
  bolsa.setAttribute("aria-label", total === 0 ? "Carrito vacío" : `Carrito, ${total} ${total === 1 ? "producto" : "productos"}`);
}
pintarContador();
alCambiarCarrito(pintarContador);

export function latirBolsa() {
  bolsa.dataset.latido = "false";
  void bolsa.offsetWidth; // reinicia la animación
  bolsa.dataset.latido = "true";
}
bolsa.addEventListener("animationend", () => { bolsa.dataset.latido = "false"; });

/* ---------- Capa superior ----------
   Un <dialog> modal tapa todo lo demás. Con la API popover, los avisos y la
   cuenta voladora se dibujan por encima aunque la ficha esté abierta. */
function subirACapaSuperior(nodo) {
  if (typeof nodo.showPopover !== "function") return;
  if (nodo.matches(":popover-open")) nodo.hidePopover();
  nodo.showPopover();
}

/* ---------- Avisos ---------- */
const zonaAvisos = document.querySelector("[data-avisos]");

// Con un modal abierto, el resto de la página queda inerte: los avisos se
// mudan adentro del modal para que su botón se pueda usar.
function ubicarAvisos() {
  const destino = document.querySelector("dialog[open]") || document.body;
  if (zonaAvisos.parentElement !== destino) destino.append(zonaAvisos);
  if (zonaAvisos.children.length) subirACapaSuperior(zonaAvisos);
}
document.addEventListener("close", () => setTimeout(ubicarAvisos), true);

export function mostrarAviso({ titulo, texto = "", foto = null, enlace = null, tipo = "", duracion = 4200 }) {
  const aviso = el("div", { class: `aviso ${tipo ? `aviso--${tipo}` : ""}` },
    foto ? el("span", { class: "aviso__foto" }, el("img", { src: foto, alt: "" })) : null,
    el("p", { class: "aviso__texto" }, el("strong", {}, titulo), texto),
    enlace ? el("a", { class: "boton boton--accion boton--chico", href: enlace.href }, enlace.texto) : null,
  );
  zonaAvisos.append(aviso);
  ubicarAvisos();
  const cerrar = () => {
    aviso.dataset.saliendo = "true";
    const quitar = () => {
      aviso.remove();
      if (!zonaAvisos.children.length && zonaAvisos.matches?.(":popover-open")) zonaAvisos.hidePopover();
    };
    aviso.addEventListener("animationend", quitar, { once: true });
    setTimeout(quitar, 400);
  };
  let timer = setTimeout(cerrar, duracion);
  aviso.addEventListener("pointerenter", () => clearTimeout(timer));
  aviso.addEventListener("pointerleave", () => { timer = setTimeout(cerrar, 1800); });
  aviso.addEventListener("focusin", () => clearTimeout(timer));
  while (zonaAvisos.children.length > 3) zonaAvisos.firstElementChild.remove();
}

/* ---------- Cuenta voladora: del botón a la bolsa ---------- */
export function volarAlCarrito(origen, color) {
  if (movimientoReducido() || !origen) {
    latirBolsa();
    return Promise.resolve();
  }
  const desde = origen.getBoundingClientRect();
  const hasta = bolsa.getBoundingClientRect();
  if (hasta.width === 0 || hasta.bottom < 0) { latirBolsa(); return Promise.resolve(); }
  const x0 = desde.left + desde.width / 2 - 11;
  const y0 = desde.top + desde.height / 2 - 11;
  const x1 = hasta.left + hasta.width / 2 - 11;
  const y1 = hasta.top + hasta.height / 2 - 11;
  const alto = Math.min(y0, y1) - 120; // arco hacia arriba
  const gota = el("span", { class: "cuenta-voladora", style: color ? `--c:${color}` : "", popover: "manual" });
  document.body.append(gota);
  subirACapaSuperior(gota);
  const animacion = gota.animate([
    { transform: `translate(${x0}px, ${y0}px) scale(0.4)`, opacity: 0 },
    { transform: `translate(${x0}px, ${y0}px) scale(1.2)`, opacity: 1, offset: 0.12 },
    { transform: `translate(${(x0 + x1) / 2}px, ${alto}px) scale(1)`, offset: 0.55 },
    { transform: `translate(${x1}px, ${y1}px) scale(0.5)`, opacity: 0.9 },
  ], { duration: 820, easing: "cubic-bezier(0.45, 0, 0.25, 1)" });
  return animacion.finished.then(() => {
    gota.remove();
    latirBolsa();
  });
}

/* ---------- Movimiento ligado al scroll ---------- */
// [data-velocidad="0.15"]: parallax sutil (translateY proporcional al scroll)
// [data-revelar]: se marca data-visible cuando entra en pantalla
const conParallax = [...document.querySelectorAll("[data-velocidad]")];
const quieto = movimientoReducido();

if (!quieto && conParallax.length) {
  const visibles = new Set();
  const io = new IntersectionObserver((entradas) => {
    entradas.forEach((e) => (e.isIntersecting ? visibles.add(e.target) : visibles.delete(e.target)));
  }, { rootMargin: "20% 0px" });
  conParallax.forEach((n) => io.observe(n));

  let enCurso = false;
  const mover = () => {
    enCurso = false;
    const centro = window.innerHeight / 2;
    visibles.forEach((n) => {
      const caja = n.getBoundingClientRect();
      const delta = (caja.top + caja.height / 2 - centro) * Number(n.dataset.velocidad);
      n.style.setProperty("--desplazo", `${delta.toFixed(1)}px`);
    });
  };
  window.addEventListener("scroll", () => {
    if (!enCurso) { enCurso = true; requestAnimationFrame(mover); }
  }, { passive: true });
  mover();
}

const revelables = document.querySelectorAll("[data-revelar]");
if (revelables.length) {
  if (quieto || !("IntersectionObserver" in window)) {
    revelables.forEach((n) => (n.dataset.visible = "true"));
  } else {
    const io = new IntersectionObserver((entradas) => {
      entradas.forEach((e) => {
        if (e.isIntersecting) {
          e.target.dataset.visible = "true";
          io.unobserve(e.target);
        }
      });
    }, { threshold: 0.2, rootMargin: "0px 0px -8% 0px" });
    revelables.forEach((n) => io.observe(n));
  }
}

raiz.classList.add("js");
