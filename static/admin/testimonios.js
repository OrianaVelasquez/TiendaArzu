// Testimonios: cargar, editar, mostrar u ocultar y borrar.
// Para mostrar uno hay que marcar que la persona dio permiso (también lo exige el servidor).
import { api, ocupado } from "./panel.js";

function leer(form) {
  return {
    nombre: form.nombre.value,
    opinion: form.opinion.value,
    puntaje: Number(form.puntaje.value),
    fecha: form.fecha.value,
    permiso: form.permiso.checked,
    activo: form.activo.checked,
  };
}

function problema(d) {
  if (!d.nombre.trim()) return "Completá el nombre.";
  if (d.opinion.trim().length < 3) return "Escribí la opinión.";
  if (d.activo && !d.permiso) return "Para mostrarla en la tienda, marcá que la persona dio permiso para publicarla.";
  return "";
}

function recargar(texto) {
  sessionStorage.setItem("aviso-panel", texto);
  location.reload();
}

async function enviar(form, ruta, datos, listo) {
  const error = form.querySelector("[data-error]");
  error.textContent = problema(datos);
  if (error.textContent) return;
  const boton = form.querySelector("button[type=submit]");
  ocupado(boton, true, "Guardando…");
  try {
    await api(ruta, { metodo: "POST", datos });
    recargar(listo(datos));
  } catch (e) {
    ocupado(boton, false);
    error.textContent = e.message;
  }
}

// Desmarcar el permiso oculta el testimonio: sin permiso no se puede mostrar.
document.querySelectorAll("form[data-testimonio], form[data-testimonio-nuevo]").forEach((form) => {
  form.permiso.addEventListener("change", () => {
    if (!form.permiso.checked) form.activo.checked = false;
  });
});

const nuevo = document.querySelector("[data-testimonio-nuevo]");
nuevo?.addEventListener("submit", (evento) => {
  evento.preventDefault();
  enviar(nuevo, "/admin/api/testimonios", leer(nuevo),
    (d) => (d.activo ? "Testimonio guardado: ya se ve en el inicio." : "Testimonio guardado, oculto."));
});

document.querySelectorAll("form[data-testimonio]").forEach((form) => {
  const id = encodeURIComponent(form.dataset.testimonio);
  form.addEventListener("submit", (evento) => {
    evento.preventDefault();
    enviar(form, `/admin/api/testimonios/${id}`, { ...leer(form), version: Number(form.dataset.version) },
      (d) => (d.activo ? "Cambios guardados: se ve en el inicio." : "Cambios guardados: no se ve en la tienda."));
  });
  form.querySelector("[data-borrar]")?.addEventListener("click", () => abrirBorrar(id));
});

const dialogo = document.querySelector("[data-dialogo-borrar]");
let borrarId = null;
function abrirBorrar(id) {
  borrarId = id;
  dialogo.querySelector("[data-borrar-error]").textContent = "";
  dialogo.showModal();
  dialogo.querySelector("[data-borrar-volver]").focus();
}
dialogo?.querySelector("[data-borrar-volver]")?.addEventListener("click", () => dialogo.close());
dialogo?.querySelector("form")?.addEventListener("submit", async (evento) => {
  evento.preventDefault();
  const boton = dialogo.querySelector("button[type=submit]");
  ocupado(boton, true, "Borrando…");
  try {
    await api(`/admin/api/testimonios/${borrarId}/eliminar`, { metodo: "POST" });
    recargar("El testimonio se borró.");
  } catch (e) {
    ocupado(boton, false);
    dialogo.querySelector("[data-borrar-error]").textContent = e.message;
  }
});
