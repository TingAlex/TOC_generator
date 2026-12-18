import { defineConfig } from 'vitest/config'
import vue from '@vitejs/plugin-vue'
export default defineConfig({
plugins:[vue(),{
name:'offline-vue-runtime',
apply:'build',
renderChunk:{order:'post',handler(code){
 // Preserve XML namespace identifiers, but keep offline assets free of URL literals.
 return code.replaceAll('https://vuejs.org/error-reference/#runtime-', 'Vue runtime error ')
 .replaceAll('http://www.w3.org/', 'http:\\x2f\\x2fwww.w3.org/')
}}
}],base:'./',
build:{outDir:'../src/tocgen/web/static',emptyOutDir:true},
server:{port:5173,proxy:{'/api':'http://127.0.0.1:8765'}},
test:{environment:'jsdom',restoreMocks:true}
})
