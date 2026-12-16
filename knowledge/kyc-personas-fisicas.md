---
title: Proceso KYC para personas físicas
domain: kyc
locale: es-ES
doc_type: procedimiento
version: 1.0
classification: synthetic-demo
authoritative: false
source_path: knowledge/kyc-personas-fisicas.md
tags: kyc,personas-fisicas,onboarding,identidad,residencia-fiscal,screening
---

# Proceso KYC para personas físicas

> Flujo sintético para demostraciones. Debe adaptarse a jurisdicción, producto, canal y evaluación
> legal antes de utilizarse en un proceso real.

## 1. Recopilación

Recopilar únicamente los datos necesarios:

- nombre legal;
- fecha y lugar de nacimiento;
- nacionalidad;
- domicilio;
- documento de identidad;
- residencia fiscal;
- actividad profesional u origen principal de fondos;
- finalidad prevista de la relación.

## 2. Verificación de identidad

Comprobar vigencia, legibilidad, consistencia del documento y correspondencia con la persona. Si
existe verificación biométrica, registrar proveedor, fecha, puntuación y resultado de controles de
liveness conforme a la política aplicable.

## 3. Screening

Realizar controles de:

- sanciones;
- personas políticamente expuestas;
- medios adversos definidos por política;
- listas internas de fraude o rechazo.

Una coincidencia es un posible resultado de búsqueda, no una conclusión automática. El analista debe
resolver nombre, fecha, nacionalidad, aliases y demás indicadores.

## 4. Perfil y nivel de riesgo

El perfil se construye con producto, jurisdicción, origen de fondos, volumen esperado, actividad y
resultados de screening. La clasificación nunca se basa en atributos sensibles no pertinentes.

## 5. Aprobación o escalado

Si no existen alertas pendientes y el expediente está completo, se solicita la aprobación definida
por política. Si faltan datos, hay inconsistencias o el riesgo supera el umbral, se escala a un
analista.

## Resultado esperado

El sistema debe registrar una decisión con fecha, versión de política, evidencias, aprobador y fecha
de revisión futura.
