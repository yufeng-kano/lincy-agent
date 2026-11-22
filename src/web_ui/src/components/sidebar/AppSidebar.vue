<script setup lang="ts">
import { useRoute } from 'vue-router'

const route = useRoute()

interface NavItem {
  name: string
  path: string
}

const navItems: NavItem[] = [
  { name: 'Monitor', path: '/monitor' },
  { name: 'Agent', path: '/chat' },
]
</script>

<template>
  <aside class="hidden md:flex w-[200px] shrink-0 border-r border-[#E5E7EB] flex-col">
    <div class="px-5 py-6">
      <span class="text-lg font-semibold text-[#111827] tracking-tight">Lincy</span>
    </div>
    <nav class="flex-1 px-3 space-y-0.5">
      <router-link
        v-for="item in navItems"
        :key="item.path"
        :to="item.path"
        class="flex items-center px-3 py-2 rounded text-sm transition-colors"
        :class="route.path.startsWith(item.path)
          ? 'text-[#111827] font-semibold bg-[#F3F4F6]'
          : 'text-[#6B7280] hover:text-[#111827] hover:bg-[#F9FAFB]'"
      >
        {{ item.name }}
      </router-link>
    </nav>
  </aside>
  <nav
    class="fixed bottom-0 left-0 right-0 z-20 border-t border-[#E5E7EB] bg-white px-2 py-2 md:hidden"
  >
    <div class="grid grid-cols-4 gap-1">
      <router-link
        v-for="item in navItems"
        :key="`mobile-${item.path}`"
        :to="item.path"
        class="flex items-center justify-center rounded px-2 py-2 text-xs transition-colors"
        :class="route.path.startsWith(item.path)
          ? 'text-[#111827] font-semibold bg-[#F3F4F6]'
          : 'text-[#6B7280]'"
      >
        {{ item.name }}
      </router-link>
    </div>
  </nav>
</template>
