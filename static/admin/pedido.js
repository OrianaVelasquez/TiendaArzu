// Detalle de un pedido: cambiar el estado (con confirmación) y sumar notas internas.
// El servidor vuelve a validar todo: este archivo solo arma los pedidos y muestra
// las respuestas.
import { api, avisar, el, fecha, ocupado } from "./panel.js";

const seccion = document.querySelector("[data-pedido]");
const referencia = seccion?.dataset.pedido;
const estadoActual = seccion?.dataset.estado;

/* ---------- Cambio de estado ---------- */
const dialogo = document.querySelector("[data-dialogo]");
const form = document.querySelector("[data-dialogo-form]");
const titulo = document.querySelector("[data-dialogo-titulo]");
const texto = document.querySelector("[data-dialogo-texto]");
const motivo = document.getElementById("motivo");
const etiquetaMotivo = document.querySelector("[data-motivo-etiqueta]");
const errorMotivo = document.getElementById("error-motivo");
const errorGeneral = document.querySelector("[data-dialogo-error]");
const confirmar = document.querySelector("[data-dialogo-confirmar]");
const volver = document.querySelector("[data-dialogo-volver]");

let elegido = null;   // { estado, pideMotivo, boton }
let recargar = false; // el pedido cambió en otro lado: el botón pasa a recargar

function limpiarErrores() {
  errorMotivo.textContent = "";
  errorGeneral.textContent = "";
  motivo.removeAttribute("aria-invalid");
}

function abrir(boton) {
  elegido = { estado: boton.dataset.accion, pideMotivo: boton.hasAttribute("data-pide-motivo"), boton };
  limpiarErrores();
  motivo.value = "";
  titulo.textContent = `${boton.dataset.textoAccion}: ${referencia}`;
  texto.textContent = boton.dataset.consecuencia || "";
  etiquetaMotivo.textContent = elegido.pideMotivo
    ? "Motivo de la cancelación (queda en el historial)"
    : "Comentario para el historial (opcional)";
  motivo.required = elegido.pideMotivo;
  confirmar.textContent = boton.dataset.textoAccion;
  confirmar.className = `boton ${elegido.estado === "cancelado" ? "boton--peligro-lleno" : "boton--accion"}`;
  dialogo.showModal();
  (elegido.pideMotivo ? motivo : confirmar).focus();
}

document.querySelectorAll("[data-accion]").forEach((boton) => {
  boton.addEventListener("click", () => abrir(boton));
});

volver?.addEventListener("click", () => dialogo.close());

form?.addEventListener("submit", async (evento) => {
  evento.preventDefault();
  if (recargar) { location.reload(); return; }
  if (!elegido) return;
  limpiarErrores();
  const comentario = motivo.value.trim();
  if (elegido.pideMotivo && comentario.length < 3) {
    errorMotivo.textContent = "Contá brevemente por qué se cancela.";
    motivo.setAttribute("aria-invalid", "true");
    motivo.focus();
    return;
  }
  ocupado(confirmar, true, "Guardando…");
  try {
    const r = await api(`/admin/api/pedidos/${encodeURIComponent(referencia)}/estado`, {
      metodo: "POST",
      datos: { estado: elegido.estado, desde: estadoActual, motivo: comentario || null },
    });
    // Se recarga para mostrar el pedido tal como quedó guardado.
    sessionStorage.setItem("aviso-panel", r.cambio
      ? `Listo: ${referencia} quedó «${r.estado_nombre}».`
      : `${referencia} ya estaba «${r.estado_nombre}».`);
    location.reload();
  } catch (error) {
    ocupado(confirmar, false);
    if (error.detalle?.campo === "motivo") {
      errorMotivo.textContent = error.message;
      motivo.setAttribute("aria-invalid", "true");
      motivo.focus();
      return;
    }
    errorGeneral.textContent = error.message;
    if (error.detalle?.codigo === "estado_cambio") {
      recargar = true;
      confirmar.textContent = "Recargar la página";
      confirmar.className = "boton boton--accion";
    }
  }
});

/* ---------- Notas internas ---------- */
const formNota = document.querySelector("[data-nota]");
const lista = document.querySelector("[data-notas]");
const campoNota = document.getElementById("nota");
const errorNota = document.getElementById("error-nota");

formNota?.addEventListener("submit", async (evento) => {
  evento.preventDefault();
  errorNota.textContent = "";
  campoNota.removeAttribute("aria-invalid");
  const valor = campoNota.value.trim();
  if (valor.length < 2) {
    errorNota.textContent = "Escribí la nota.";
    campoNota.setAttribute("aria-invalid", "true");
    campoNota.focus();
    return;
  }
  const boton = formNota.querySelector("button[type=submit]");
  ocupado(boton, true, "Guardando…");
  try {
    const r = await api(`/admin/api/pedidos/${encodeURIComponent(referencia)}/notas`, {
      metodo: "POST", datos: { texto: valor },
    });
    lista.prepend(el("li", { class: "nota es-nueva" },
      el("p", { class: "nota__texto", text: r.nota.texto }),
      el("p", { class: "nota__pie", text: `${r.nota.usuario}, ${fecha(r.nota.fecha)}` })));
    campoNota.value = "";
    avisar("Nota guardada.");
  } catch (error) {
    errorNota.textContent = error.message;
    campoNota.setAttribute("aria-invalid", "true");
  } finally {
    ocupado(boton, false);
  }
});
