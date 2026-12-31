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

/* ---------- Envío a cotizar ---------- */
// El servidor recalcula el total (productos guardados + envío): acá solo se
// muestra una vista previa mientras se escribe.
const envio = document.querySelector("[data-envio]");
const formEnvio = document.querySelector("[data-envio-form]");
const campoCosto = document.getElementById("costo-envio");
const vistaEnvio = document.querySelector("[data-envio-vista]");
const errorEnvio = document.getElementById("error-envio");
const costoVisto = envio?.dataset.costo === "" ? null : Number(envio?.dataset.costo);
const subtotal = envio?.dataset.subtotal === "" ? null : Number(envio?.dataset.subtotal);
const formatoPesos = (n) => `$ ${Math.round(n).toLocaleString("es-AR")}`;

// "6.500", "$ 6500" o "6500" → 6500. Decimales o letras → null.
function leerCosto(texto) {
  const limpio = texto.replace(/[\s$]/g, "").replace(/\.(?=\d{3}(\D|$))/g, "");
  if (!/^\d{1,8}$/.test(limpio)) return null;
  return Number(limpio);
}

campoCosto?.addEventListener("input", () => {
  errorEnvio.textContent = "";
  campoCosto.removeAttribute("aria-invalid");
  const costo = leerCosto(campoCosto.value);
  vistaEnvio.textContent = costo === null || subtotal === null
    ? "Total con envío: se calcula al escribir el costo."
    : `Total con envío: ${formatoPesos(subtotal + costo)} (${formatoPesos(subtotal)} de productos más ${formatoPesos(costo)} de envío).`;
});

formEnvio?.addEventListener("submit", async (evento) => {
  evento.preventDefault();
  const costo = leerCosto(campoCosto.value);
  if (costo === null || costo > 10_000_000) {
    errorEnvio.textContent = "Escribí el costo en pesos, sin centavos. Por ejemplo: 6500.";
    campoCosto.setAttribute("aria-invalid", "true");
    campoCosto.focus();
    return;
  }
  const boton = formEnvio.querySelector("button[type=submit]");
  ocupado(boton, true, "Guardando…");
  try {
    const r = await api(`/admin/api/pedidos/${encodeURIComponent(referencia)}/envio`, {
      metodo: "POST", datos: { costo, costo_visto: costoVisto },
    });
    sessionStorage.setItem("aviso-panel",
      `Listo: envío de ${formatoPesos(r.costo_envio)} guardado. El total de ${referencia} quedó en ${formatoPesos(r.total)}.`);
    location.reload();
  } catch (error) {
    ocupado(boton, false);
    errorEnvio.textContent = error.message;
    campoCosto.setAttribute("aria-invalid", "true");
  }
});

const aceptar = document.querySelector("[data-envio-aceptar]");
const errorAceptar = document.querySelector("[data-envio-aceptar-error]");
aceptar?.addEventListener("click", async () => {
  errorAceptar.textContent = "";
  ocupado(aceptar, true, "Guardando…");
  try {
    await api(`/admin/api/pedidos/${encodeURIComponent(referencia)}/envio/aceptado`, {
      metodo: "POST", datos: { costo_visto: costoVisto },
    });
    sessionStorage.setItem("aviso-panel", `Listo: quedó registrado que quien compra aceptó el envío. Ya podés confirmar el pago de ${referencia}.`);
    location.reload();
  } catch (error) {
    ocupado(aceptar, false);
    errorAceptar.textContent = error.message;
  }
});

/* ---------- Correos automáticos: reenviar ---------- */
// Manda cuántos intentos se veían: si otro clic ya lo reenvió, el servidor no
// lo manda de nuevo y pide recargar.
document.querySelectorAll("[data-correo-reenviar]").forEach((boton) => {
  const item = boton.closest("[data-correo]");
  const error = item.querySelector("[data-correo-error]");
  boton.addEventListener("click", async () => {
    error.textContent = "";
    ocupado(boton, true, "Enviando…");
    try {
      const r = await api(`/admin/api/pedidos/${encodeURIComponent(referencia)}/correo`, {
        metodo: "POST", datos: { destino: item.dataset.correo, intentos_visto: Number(item.dataset.intentos) },
      });
      sessionStorage.setItem("aviso-panel", r.ok
        ? (r.modo === "gmail" ? `Listo: correo reenviado (${referencia}).` : `Correo generado en modo de prueba (${referencia}): no salió ningún correo real.`)
        : `No se pudo enviar el correo de ${referencia}. ${r.error || ""}`.trim());
      location.reload();
    } catch (e) {
      ocupado(boton, false);
      error.textContent = e.message;
    }
  });
});
