// Paleta de colores (etapa D2): agregar, editar, desactivar y volver a activar.
// Cambiar un color de la paleta no cambia los productos que ya lo usan.
import { api, ocupado } from "./panel.js";

const HEX = /^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/;
const datos = JSON.parse(document.getElementById("datos-colores")?.textContent || "{}");
const MAX = datos.maxNombre || 30;

function normalizar(texto) {
  let valor = String(texto || "").trim().toLowerCase();
  if (valor && !valor.startsWith("#")) valor = `#${valor}`;
  return valor;
}

function enlazar(picker, hex, muestra) {
  picker?.addEventListener("input", () => {
    hex.value = picker.value;
    muestra?.setAttribute("fill", picker.value);
  });
  hex?.addEventListener("input", () => {
    const v = normalizar(hex.value);
    if (/^#[0-9a-f]{6}$/.test(v)) picker.value = v;
    if (HEX.test(v)) muestra?.setAttribute("fill", v);
  });
}

function problema(nombre, hex) {
  if (!nombre) return "Escribí el nombre del color.";
  if (nombre.length > MAX) return `El nombre puede tener hasta ${MAX} caracteres.`;
  if (!HEX.test(hex)) return "Escribí un código como #49b976.";
  return "";
}

function recargar(texto) {
  sessionStorage.setItem("aviso-panel", texto);
  location.reload();
}

/* ---------- Agregar ---------- */
const nuevo = document.querySelector("[data-nuevo-color]");
enlazar(document.getElementById("nuevo-picker"), document.getElementById("nuevo-hex"));
nuevo?.addEventListener("submit", async (evento) => {
  evento.preventDefault();
  const error = document.getElementById("error-nuevo");
  const nombre = nuevo.nombre.value.trim().replace(/\s+/g, " ");
  const hex = normalizar(nuevo.hex.value);
  error.textContent = problema(nombre, hex);
  if (error.textContent) return;
  const boton = nuevo.querySelector("button[type=submit]");
  ocupado(boton, true, "Agregando…");
  try {
    await api("/admin/api/colores", { metodo: "POST", datos: { nombre, hex } });
    recargar(`${nombre} se agregó a la paleta.`);
  } catch (e) {
    ocupado(boton, false);
    error.textContent = e.message;
  }
});

/* ---------- Editar, desactivar y volver a activar ---------- */
document.querySelectorAll("[data-color]").forEach((li) => {
  const id = li.dataset.color;
  const form = li.querySelector("form");
  const error = li.querySelector(".campo__error");
  enlazar(form.querySelector("[data-picker]"), form.hex, form.querySelector("[data-muestra]"));

  form.addEventListener("submit", async (evento) => {
    evento.preventDefault();
    const nombre = form.nombre.value.trim().replace(/\s+/g, " ");
    const hex = normalizar(form.hex.value);
    error.textContent = problema(nombre, hex);
    if (error.textContent) return;
    const boton = form.querySelector("button[type=submit]");
    ocupado(boton, true, "Guardando…");
    try {
      await api(`/admin/api/colores/${encodeURIComponent(id)}`, { metodo: "POST", datos: { nombre, hex } });
      recargar(`${nombre} quedó guardado. Los productos que ya lo usan no cambian.`);
    } catch (e) {
      ocupado(boton, false);
      error.textContent = e.message;
    }
  });

  li.querySelector("[data-activar]")?.addEventListener("click", async (evento) => {
    const boton = evento.currentTarget;
    const accion = boton.dataset.activar;
    ocupado(boton, true, "Un momento…");
    try {
      await api(`/admin/api/colores/${encodeURIComponent(id)}/${accion}`, { metodo: "POST" });
      recargar(accion === "activar" ? "Color activado." : "Color desactivado: ya no aparece al elegir colores.");
    } catch (e) {
      ocupado(boton, false);
      error.textContent = e.message;
    }
  });
});
