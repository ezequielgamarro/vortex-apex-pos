/**
 * fechas.js — Lectura de fechas que manda el backend.
 *
 * El backend guarda y devuelve las fechas en UTC sin zona horaria
 * ("2026-12-08T13:44:00"). `new Date()` interpreta ese texto como hora LOCAL,
 * así que en Argentina (UTC-3) todo se mostraba 3 horas adelantado.
 * Este módulo es el único punto donde se convierte: si el texto no trae
 * zona, se lo toma como UTC.
 */

const TIENE_ZONA = /(Z|[+-]\d{2}:?\d{2})$/i;
const SOLO_FECHA = /^\d{4}-\d{2}-\d{2}$/;

/**
 * Convierte una fecha del servidor en `Date` (hora local del navegador).
 * @param {string|Date|null|undefined} valor
 * @returns {Date|null} null si viene vacía o no se puede leer.
 */
export function fechaServidor(valor) {
  if (!valor) return null;
  if (valor instanceof Date) return valor;
  const texto = String(valor).trim();
  // Una fecha sola (AAAA-MM-DD) es un día de calendario, no un instante.
  let iso = TIENE_ZONA.test(texto) ? texto : `${texto}Z`;
  if (SOLO_FECHA.test(texto)) iso = `${texto}T00:00:00`;
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? null : d;
}

/** DD/MM/AAAA HH:MM en hora local, o '—'. */
export function fechaHoraLocal(valor) {
  const d = fechaServidor(valor);
  if (!d) return '—';
  return d.toLocaleString('es-CL', {
    day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit',
  });
}
