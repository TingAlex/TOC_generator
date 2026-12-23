import {expect, test} from 'vitest'
import {hubUrl} from './hubUrl'
test('lesson links stay on the browser host and preserve HTTPS', () => {
  expect(hubUrl('/bank/mine?clip=42', new URL('https://teacher.local:8771/') as unknown as Location).href)
    .toBe('https://teacher.local:8790/#/bank/mine?clip=42')
})
