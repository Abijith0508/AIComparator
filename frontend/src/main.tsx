import { Component, type ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import App from './App.tsx'
import './App.css'

// A render error shows its message instead of unmounting everything to a blank page.
class Boundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null }
  static getDerivedStateFromError(error: Error) { return { error } }
  render() {
    if (!this.state.error) return this.props.children
    return (
      <div className="banner err">
        <b>The inspector crashed:</b> {this.state.error.message}
        <div><button onClick={() => this.setState({ error: null })}>Try again</button></div>
      </div>
    )
  }
}

createRoot(document.getElementById('root')!).render(<Boundary><App /></Boundary>)
