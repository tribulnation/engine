// The router needs a browser and a started app, and no test has either: navigation is a spy every test can assert on.
import { vi } from 'vitest'

vi.mock('$app/navigation', () => ({ goto: vi.fn(), beforeNavigate: vi.fn(), afterNavigate: vi.fn() }))
