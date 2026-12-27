// Editor de colores de un producto (etapa D2): una fila por color, con nombre,
// código, stock (cuando corresponde), «Se vende» y orden. Se usa al crear un
// producto, al editar sus colores y al separar un stock compartido.
//
// La paleta es solo una ayuda: elegir un color de la paleta copia su nombre y
// su código. También se puede crear un color acá mismo y, si se quiere,
// guardarlo en la paleta.
import { el } from "./panel.js";

const HEX = /^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/;
let contador = 0;

// «Rosa», «rosa» y «Rosá» son el mismo nombre (igual que en el servidor)
export const claveColor = (nombre) =>
  String(nombre || "").trim().toLocaleLowerCase("es").normalize("NFD").replace(/\p{Mn}/gu, "").replace(/\s+/g, " ");

const hexLargo = (hex) => (/^#[0-9a-f]{3}$/.test(hex) ? `#${[...hex.slice(1)].map((c) => c + c).join("")}` : hex);

function normalizarHex(texto) {
  let valor = String(texto || "").trim().toLowerCase();
  if (valor && !valor.startsWith("#")) valor = `#${valor}`;
  return valor;
}

/**
 * opciones:
 *   items        [{id?, nombre, hex, activa, stock?, stockActual?, abiertos?}]
 *   paleta       [{nombre, hex}]
 *   max          máximo de colores
 *   maxNombre    largo máximo del nombre
 *   conStock     (item) => true si la fila lleva campo de stock
 *   etiquetaStock texto del campo de stock
 *   habilitar    mostrar «Se vende»
 *   alCambiar    () => void (cualquier cambio)
 *   quitar       (item) => { motivo?: string, hacer?: async () => void } para colores ya guardados
 */
export function editorColores(raiz, opciones) {
  const o = { max: 12, maxNombre: 30, habilitar: true, etiquetaStock: "Stock", conStock: () => true, ...opciones };
  const items = (o.items || []).map((i) => ({ activa: true, ...i, clave: ++contador }));
  const avisar = () => o.alCambiar?.();

  const lista = el("ol", { class: "colores-filas", role: "list", "aria-label": "Colores del producto" });
  const vacio = el("p", { class: "vacio", text: "Sin colores: en la tienda no se pide elegir uno." });
  const paletaCaja = el("div", { class: "paleta-chips", role: "group", "aria-label": "Colores de la paleta" });
  const errorAgregar = el("p", { class: "campo__error", role: "alert" });
  const sufijo = ++contador;
  const otroNombre = el("input", { class: "campo__control", id: `otro-nombre-${sufijo}`, type: "text",
    maxlength: String(o.maxNombre), autocomplete: "off", placeholder: "Por ejemplo: Verde agua" });
  const otroPicker = el("input", { class: "agregar-color__muestra", id: `otro-picker-${sufijo}`, type: "color", value: "#49b976" });
  const otroHex = el("input", { class: "campo__control", id: `otro-hex-${sufijo}`, type: "text", value: "#49b976",
    maxlength: "7", autocomplete: "off", spellcheck: "false" });
  const otroPaleta = el("input", { type: "checkbox", id: `otro-paleta-${sufijo}`, checked: true });
  const botonOtro = el("button", { class: "boton boton--borde", type: "button", text: "Agregar color" });

  otroPicker.addEventListener("input", () => { otroHex.value = otroPicker.value; });
  otroHex.addEventListener("input", () => {
    const v = hexLargo(normalizarHex(otroHex.value));
    if (/^#[0-9a-f]{6}$/.test(v)) otroPicker.value = v;
  });

  const agregarCaja = el("div", { class: "agregar-colores" },
    el("p", { class: "agregar-colores__titulo", text: "Agregar un color" }),
    paletaCaja,
    el("div", { class: "agregar-color agregar-color--otro" },
      el("div", { class: "campo" }, el("label", { class: "campo__etiqueta", for: otroNombre.id, text: "Nombre del color" }), otroNombre),
      el("label", { class: "sr", for: otroPicker.id, text: "Elegir el color" }), otroPicker,
      el("div", { class: "campo campo--codigo" }, el("label", { class: "campo__etiqueta", for: otroHex.id, text: "Código" }), otroHex),
      botonOtro),
    el("label", { class: "casilla", for: otroPaleta.id }, otroPaleta, " Guardar también en la paleta"),
    errorAgregar);

  raiz.replaceChildren(lista, vacio, agregarCaja);

  const usado = (nombre) => items.some((i) => claveColor(i.nombre) === claveColor(nombre));

  function agregar(color) {
    errorAgregar.textContent = "";
    if (items.length >= o.max) { errorAgregar.textContent = `Hasta ${o.max} colores por producto.`; return false; }
    if (usado(color.nombre)) { errorAgregar.textContent = `Ya hay un color «${color.nombre}».`; return false; }
    items.push({ nombre: color.nombre, hex: color.hex, activa: true, stock: 0, a_paleta: !!color.a_paleta, clave: ++contador });
    pintar();
    avisar();
    lista.lastElementChild?.querySelector("[data-stock], [data-nombre]")?.focus();
    return true;
  }

  botonOtro.addEventListener("click", () => {
    const nombre = otroNombre.value.trim().replace(/\s+/g, " ");
    const hex = normalizarHex(otroHex.value);
    if (!nombre) { errorAgregar.textContent = "Escribí el nombre del color."; otroNombre.focus(); return; }
    if (nombre.length > o.maxNombre) { errorAgregar.textContent = `Hasta ${o.maxNombre} caracteres.`; otroNombre.focus(); return; }
    if (!HEX.test(hex)) { errorAgregar.textContent = "Escribí un código como #49b976."; otroHex.focus(); return; }
    if (agregar({ nombre, hex, a_paleta: otroPaleta.checked })) otroNombre.value = "";
  });

  function pintarPaleta() {
    const disponibles = (o.paleta || []).filter((c) => !usado(c.nombre));
    paletaCaja.replaceChildren(...disponibles.map((c) => {
      const punto = el("span", { class: "chip-color__muestra", "aria-hidden": "true" });
      punto.style.setProperty("--c", c.hex);
      const chip = el("button", { class: "chip-color", type: "button", "aria-label": `Agregar ${c.nombre}` }, punto, c.nombre);
      chip.addEventListener("click", () => agregar({ nombre: c.nombre, hex: c.hex }));
      return chip;
    }));
    paletaCaja.hidden = disponibles.length === 0;
  }

  function mover(indice, paso) {
    const destino = indice + paso;
    if (destino < 0 || destino >= items.length) return;
    [items[indice], items[destino]] = [items[destino], items[indice]];
    pintar();
    avisar();
    lista.children[destino]?.querySelector(paso < 0 ? "[data-antes]" : "[data-despues]")?.focus();
  }

  function fila(item, i) {
    const base = `color-${item.clave}`;
    const muestra = el("span", { class: "color-fila__muestra", "aria-hidden": "true" });
    muestra.style.setProperty("--c", item.hex);
    const nombre = el("input", { class: "campo__control", id: `${base}-nombre`, type: "text", value: item.nombre,
      maxlength: String(o.maxNombre), autocomplete: "off", "data-nombre": true, "aria-describedby": `${base}-error` });
    const picker = el("input", { class: "agregar-color__muestra", id: `${base}-picker`, type: "color", value: hexLargo(item.hex) });
    const hex = el("input", { class: "campo__control", id: `${base}-hex`, type: "text", value: item.hex, maxlength: "7",
      autocomplete: "off", spellcheck: "false", "aria-describedby": `${base}-error` });
    nombre.addEventListener("input", () => { item.nombre = nombre.value; pintarPaleta(); avisar(); });
    picker.addEventListener("input", () => {
      item.hex = picker.value; hex.value = picker.value; muestra.style.setProperty("--c", item.hex); avisar();
    });
    hex.addEventListener("input", () => {
      item.hex = normalizarHex(hex.value);
      if (HEX.test(item.hex)) { muestra.style.setProperty("--c", item.hex); picker.value = hexLargo(item.hex); }
      avisar();
    });

    const campos = [
      el("div", { class: "campo" }, el("label", { class: "campo__etiqueta", for: nombre.id, text: "Nombre" }), nombre),
      el("div", { class: "campo campo--codigo" },
        el("label", { class: "campo__etiqueta", for: hex.id, text: "Código" }),
        el("span", { class: "color-fila__codigo" }, el("label", { class: "sr", for: picker.id, text: `Elegir el color ${item.nombre}` }), picker, hex)),
    ];
    if (o.conStock(item)) {
      const stock = el("input", { class: "campo__control", id: `${base}-stock`, type: "number", inputmode: "numeric",
        min: "0", max: "100000", step: "1", value: String(item.stock ?? 0), "data-stock": true, "aria-describedby": `${base}-error` });
      stock.addEventListener("input", () => { item.stock = stock.value === "" ? NaN : Number(stock.value); avisar(); });
      campos.push(el("div", { class: "campo campo--stock-color" },
        el("label", { class: "campo__etiqueta", for: stock.id, text: o.etiquetaStock }), stock));
    } else if (item.id) {
      campos.push(el("p", { class: "color-fila__dato" },
        `${item.stockActual} ${item.stockActual === 1 ? "unidad" : "unidades"}`,
        item.abiertos ? ` · ${item.abiertos} ${item.abiertos === 1 ? "pedido abierto" : "pedidos abiertos"}` : ""));
    }

    let interruptor = null;
    if (o.habilitar) {
      const casilla = el("input", { type: "checkbox", id: `${base}-activa`, checked: item.activa !== false });
      casilla.addEventListener("change", () => {
        item.activa = casilla.checked;
        li.classList.toggle("es-deshabilitada", !item.activa);
        avisar();
      });
      interruptor = el("label", { class: "casilla color-fila__activa", for: casilla.id }, casilla, " Se vende");
    }

    // Quitar: un color nuevo se quita de la lista; uno guardado pasa por el servidor
    const permiso = item.id && o.quitar ? o.quitar(item) : {};
    const quitar = el("button", { class: "boton boton--peligro boton--chico", type: "button", "data-quitar": true,
      disabled: !!permiso.motivo, "aria-label": `Quitar ${item.nombre || "este color"}`, text: "Quitar",
      "aria-describedby": permiso.motivo ? `${base}-motivo` : null });
    quitar.addEventListener("click", () => {
      if (item.id) { permiso.hacer?.(); return; }
      items.splice(i, 1);
      pintar();
      avisar();
    });

    const li = el("li", { class: `color-fila${item.activa === false ? " es-deshabilitada" : ""}`, "data-clave": item.clave },
      muestra,
      el("div", { class: "color-fila__campos" }, ...campos),
      el("div", { class: "color-fila__pie" },
        interruptor,
        el("span", { class: "color-fila__botones" },
          el("button", { class: "boton boton--borde boton--chico", type: "button", "data-antes": true, disabled: i === 0,
            "aria-label": `Mover ${item.nombre} antes`, text: "Antes" }),
          el("button", { class: "boton boton--borde boton--chico", type: "button", "data-despues": true,
            disabled: i === items.length - 1, "aria-label": `Mover ${item.nombre} después`, text: "Después" }),
          quitar)),
      permiso.motivo ? el("p", { class: "color-fila__motivo", id: `${base}-motivo`, text: permiso.motivo }) : null,
      el("p", { class: "campo__error color-fila__error", id: `${base}-error`, role: "alert" }));
    li.querySelector("[data-antes]").addEventListener("click", () => mover(i, -1));
    li.querySelector("[data-despues]").addEventListener("click", () => mover(i, 1));
    return li;
  }

  function pintar() {
    lista.replaceChildren(...items.map(fila));
    vacio.hidden = items.length > 0;
    agregarCaja.hidden = items.length >= o.max;
    pintarPaleta();
  }

  /** Errores locales por fila. Devuelve el primer control con problema, o null. */
  function validar() {
    let primero = null;
    const vistas = new Set();
    items.forEach((item, i) => {
      const li = lista.children[i];
      const error = li.querySelector(".color-fila__error");
      li.querySelectorAll("[aria-invalid]").forEach((c) => c.removeAttribute("aria-invalid"));
      let problema = "", control = null;
      const nombre = String(item.nombre || "").trim();
      if (!nombre) { problema = "Escribí el nombre del color."; control = "[data-nombre]"; }
      else if (vistas.has(claveColor(nombre))) { problema = `«${nombre}» está repetido: cada color necesita un nombre distinto.`; control = "[data-nombre]"; }
      else if (!HEX.test(item.hex)) { problema = "Escribí un código como #49b976."; control = "input[type=text]:not([data-nombre])"; }
      else if (o.conStock(item) && !(Number.isInteger(item.stock) && item.stock >= 0 && item.stock <= 100000)) {
        problema = "El stock tiene que ser un número entero, de 0 a 100000."; control = "[data-stock]";
      }
      vistas.add(claveColor(nombre));
      error.textContent = problema;
      if (problema) {
        const nodo = li.querySelector(control);
        nodo?.setAttribute("aria-invalid", "true");
        primero ||= nodo;
      }
    });
    return primero;
  }

  /** Error del servidor para la fila `indice` (loc = ["body", "variantes", indice, campo]). */
  function errorEnFila(indice, mensaje) {
    const li = lista.children[indice];
    if (!li) return null;
    li.querySelector(".color-fila__error").textContent = mensaje;
    return li.querySelector("[data-nombre]");
  }

  pintar();
  return { items, pintar, validar, errorEnFila, error: errorAgregar };
}
