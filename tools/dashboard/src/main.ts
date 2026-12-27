import { createApp } from 'vue'
import App from './App.vue'

import 'vuetify/styles'
import '@mdi/font/css/materialdesignicons.css'
import { createVuetify } from 'vuetify'
// Vuetify 4 does not register its components globally on `app.use(vuetify)`; without this the tags
// render as unknown elements and the page looks like unstyled HTML (measured, not guessed).
import * as components from 'vuetify/components'
import * as directives from 'vuetify/directives'

/**
 * The board follows the house frontend standard: Vue 3 + Vuetify (M3), theme colours defined once here,
 * geometry through props/defaults rather than ad-hoc CSS.
 */
const vuetify = createVuetify({
  components,
  directives,
  theme: {
    defaultTheme: 'labLight',
    themes: {
      labLight: {
        dark: false,
        colors: {
          // Same greys as the app's design tokens, so the board and the product read as one system.
          background: '#F4F6F3',
          surface: '#FFFFFF',
          'surface-variant': '#EDF1EA',
          primary: '#3E6B35',
          secondary: '#2E6B5E',
          success: '#2E7D32',
          warning: '#B35C00',
          error: '#B3261E',
          info: '#1565C0',
        },
      },
    },
  },
  defaults: {
    VBtn: { rounded: 4 },
    VCard: { rounded: 12 },
    VChip: { rounded: 'pill' },
    VIcon: { size: 20 },
    VDataTable: { density: 'compact' },
  },
})

createApp(App).use(vuetify).mount('#app')
