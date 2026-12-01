-- ============================================================================================
-- Bloco 19 · Universo PP (Primeiro Preço) e Regra de Negócio da equipe (27/11/2026)
-- Rode uma vez no SQL Editor do Supabase. Pode rodar de novo sem problema (só cria o que falta).
-- ============================================================================================

-- 19.1 Linha e unidade de medida do produto na dim_produto (não mexe em nenhuma outra coluna)
alter table public.dim_produto add column if not exists linha          text;
alter table public.dim_produto add column if not exists unidade_medida text;

-- grava a LINHA (importação de Proporções) só nos produtos que já existem na dim_produto
create or replace function public.atualizar_linhas(dados jsonb)
returns integer language sql security definer set search_path = public as $$
  with d as (
    select (x->>'id_produto')::bigint as id_produto, upper(trim(x->>'linha')) as linha
    from jsonb_array_elements(dados) as x
  ), u as (
    update public.dim_produto p set linha = d.linha
    from d where p.id_produto = d.id_produto and d.linha <> ''
    returning 1
  )
  select count(*)::integer from u;
$$;

-- grava a unidade de medida lida da descrição só onde ainda está vazia
create or replace function public.preencher_unidades(dados jsonb)
returns integer language sql security definer set search_path = public as $$
  with d as (
    select (x->>'id_produto')::bigint as id_produto, upper(trim(x->>'unidade_medida')) as unidade
    from jsonb_array_elements(dados) as x
  ), u as (
    update public.dim_produto p set unidade_medida = d.unidade
    from d where p.id_produto = d.id_produto and coalesce(p.unidade_medida, '') = '' and d.unidade <> ''
    returning 1
  )
  select count(*)::integer from u;
$$;

-- 19.2 Regra de Negócio: o formato de acompanhamento passa a ficar gravado (mercado = Mercado − 0,01; curva = Curva de venda)
alter table public.parametros_preco add column if not exists formato text default 'mercado';

-- 19.3 Universo PP: uma configuração por estado inteiro (filial = '') ou por filial
create table if not exists public.universo_pp (
  estado          text not null,
  filial          text not null default '',
  config          jsonb not null default '{}'::jsonb,   -- {"categorias": [...], "low": {"CATEGORIA|LINHA|UNIDADE": id_produto}}
  atualizado_em   timestamptz not null default now(),
  atualizado_por  text,
  primary key (estado, filial)
);
