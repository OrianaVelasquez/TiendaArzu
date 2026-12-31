// Biblioteca de imágenes: subir varias fotos (de a una por vez) y vaciar la papelera.
// El servidor valida y procesa cada foto: acá solo se adelantan los avisos más
// comunes (demasiadas fotos, archivo muy pesado) y se muestra cómo va cada una.
import { api, avisar, el, ocupado } from "./panel.js";

const zona = document.querySelector("[data-subir]");
const bandeja = document.querySelector("[data-bandeja]");
const entrada = document.querySelector("[data-archivos]");
const lista = document.querySelector("[data-subidas]");
const pie = document.querySelector("[data-subidas-pie]");
const resumen = document.querySelector("[data-subidas-resumen]");
const LOTE = Number(zona?.dataset.lote || 10);
const MAX_BYTES = Number(zona?.dataset.maxMb || 10) * 1024 * 1024;
const VISTA_PREVIA = /^image\/(jpeg|png|webp)$/;   // HEIC no se puede previsualizar en el navegador

let subiendo = false;

function fila(archivo) {
  const marco = el("span", { class: "subida__marco", "aria-hidden": "true" });
  if (VISTA_PREVIA.test(archivo.type)) {
    const url = URL.createObjectURL(archivo);
    const img = el("img", { class: "subida__img", src: url, alt: "" });
    img.addEventListener("load", () => URL.revokeObjectURL(url), { once: true });
    // Si el navegador no puede mostrarla, el marco queda vacío en vez del ícono roto.
    img.addEventListener("error", () => { URL.revokeObjectURL(url); img.remove(); }, { once: true });
    marco.append(img);
  }
  const estado = el("span", { class: "subida__estado", text: "En espera" });
  const nodo = el("li", { class: "subida es-espera" },
    el("span", { class: "subida__cuenta", "aria-hidden": "true" }), marco,
    el("span", { class: "subida__nombre", text: archivo.name || "Foto" }), estado);
  lista.append(nodo);
  return {
    nodo,
    poner(clase, texto) {
      nodo.className = `subida ${clase}`;
      estado.textContent = texto;
    },
  };
}

async function subir(archivos) {
  if (subiendo || !archivos.length) return;
  subiendo = true;
  lista.replaceChildren();
  pie.hidden = true;
  entrada.disabled = true;

  const elegidos = archivos.slice(0, LOTE);
  const sobrantes = archivos.length - elegidos.length;
  const filas = elegidos.map((archivo) => ({ archivo, fila: fila(archivo) }));
  let nuevas = 0, repetidas = 0, errores = 0;

  for (const { archivo, fila: f } of filas) {
    if (archivo.size > MAX_BYTES) {
      f.poner("es-error", `Pesa más de ${MAX_BYTES / 1024 / 1024} MB: no se subió.`);
      errores++;
      continue;
    }
    f.poner("es-proceso", "Subiendo y preparando…");
    try {
      const r = await api("/admin/api/medios", { metodo: "POST", archivo });
      if (r.nuevo) {
        f.poner("es-lista", "Lista");
        nuevas++;
      } else {
        f.poner("es-repetida", r.medio.estado === "papelera"
          ? "Ya estaba, en la papelera: restaurala desde ahí."
          : "Ya estaba en la biblioteca: no se duplicó.");
        repetidas++;
      }
    } catch (error) {
      f.poner("es-error", error.message);
      errores++;
      if (error.estado === 503 || error.estado === 429) break;   // no tiene sentido seguir
    }
  }

  const partes = [];
  if (nuevas) partes.push(`${nuevas} ${nuevas === 1 ? "foto nueva" : "fotos nuevas"}`);
  if (repetidas) partes.push(`${repetidas} ya ${repetidas === 1 ? "estaba" : "estaban"}`);
  if (errores) partes.push(`${errores} con problemas`);
  if (sobrantes) partes.push(`${sobrantes} sin subir: el máximo es ${LOTE} por vez`);
  const texto = partes.join(", ") + ".";
  subiendo = false;
  entrada.disabled = false;
  entrada.value = "";

  if (!errores && !sobrantes && (nuevas || repetidas)) {
    sessionStorage.setItem("aviso-panel", `Listo: ${texto}`);
    location.reload();
    return;
  }
  resumen.textContent = texto.charAt(0).toUpperCase() + texto.slice(1);
  pie.hidden = false;
  avisar(resumen.textContent);
}

entrada?.addEventListener("change", () => subir([...entrada.files]));
document.querySelector("[data-recargar]")?.addEventListener("click", () => location.reload());

// Arrastrar y soltar (en la computadora)
if (bandeja) {
  ["dragenter", "dragover"].forEach((tipo) => bandeja.addEventListener(tipo, (e) => {
    e.preventDefault();
    if (!subiendo) bandeja.classList.add("es-destino");
  }));
  ["dragleave", "drop"].forEach((tipo) => bandeja.addEventListener(tipo, (e) => {
    e.preventDefault();
    bandeja.classList.remove("es-destino");
  }));
  bandeja.addEventListener("drop", (e) => subir([...(e.dataTransfer?.files || [])]));
  // Soltar fuera de la bandeja no abre la foto en el navegador
  window.addEventListener("dragover", (e) => e.preventDefault());
  window.addEventListener("drop", (e) => e.preventDefault());
}

// Aviso si se intenta salir a mitad de una subida
window.addEventListener("beforeunload", (e) => {
  if (subiendo) e.preventDefault();
});

/* ---------- Vaciar la papelera (solo la dueña) ---------- */
const vaciar = document.querySelector("[data-vaciar]");
const dialogo = document.querySelector("[data-dialogo-vaciar]");
const confirmar = document.querySelector("[data-vaciar-confirmar]");
const errorVaciar = document.querySelector("[data-vaciar-error]");

vaciar?.addEventListener("click", () => {
  errorVaciar.textContent = "";
  dialogo.showModal();
  dialogo.querySelector("[data-dialogo-volver]").focus();
});
dialogo?.querySelector("[data-dialogo-volver]")?.addEventListener("click", () => dialogo.close());
dialogo?.querySelector("form")?.addEventListener("submit", async (evento) => {
  evento.preventDefault();
  ocupado(confirmar, true, "Borrando…");
  try {
    const r = await api("/admin/api/medios/papelera/vaciar", { metodo: "POST" });
    const texto = r.borradas === 1 ? "Se borró 1 foto del todo." : `Se borraron ${r.borradas} fotos del todo.`;
    sessionStorage.setItem("aviso-panel", r.en_uso
      ? `${texto} ${r.en_uso} ${r.en_uso === 1 ? "quedó" : "quedaron"} en la papelera porque se usa${r.en_uso === 1 ? "" : "n"}.`
      : texto);
    location.reload();
  } catch (error) {
    ocupado(confirmar, false);
    errorVaciar.textContent = error.message;
  }
});
