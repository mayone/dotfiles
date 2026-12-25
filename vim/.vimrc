" Linked to ~/.vimrc by link.sh. One file without a plugin manager: the color
" scheme and the comment package come with Vim, and an older Vim skips them

set encoding=utf-8

" What Vim sets when there is no vimrc: syntax highlighting, the settings and
" the indentation of each file type, and the last position in a file
unlet! skip_defaults_vim
runtime defaults.vim

let mapleader = ' '

augroup vimrc
  autocmd!
augroup END

" -- general -------------------------------------------------------------------

set history=500
set nomodeline
set lazyredraw                            " don't redraw while running macros
set mouse=                                " the terminal keeps the mouse
set ttimeoutlen=50                        " Esc leaves insert mode at once

" -- files ---------------------------------------------------------------------

" The first encoding that fits the whole file wins. latin1 fits every file, so
" it comes last. GB18030 and EUC-JP are left out: cp950 takes nearly all of
" their files first, and GB18030 would also take latin1 text such as `für`
set fileencodings=ucs-bom,utf-8,cp950,latin1
set fileformats=unix,dos

" Undo also works after a file was closed
let &undodir = $HOME . '/.local/state/vim/undo'
silent! call mkdir(&undodir, 'p', 0700)
set undofile

" `sudoedit` and `kubectl edit` write secrets to a temporary file and delete it
" afterwards. Such a file gets no undo file, and Vim saves nothing to
" ~/.viminfo, where deleted text would stay. After `:write /tmp/copy`, the
" buffer is still the other file, so that does not count
autocmd vimrc BufNewFile,BufReadPre,BufWritePre
      \ $TMPDIR/*,{,/private}/tmp/*,{,/private}/var/tmp/*,/dev/shm/*,
      \*/var/folders/*
      \ if expand('<afile>:p') ==# expand('%:p') |
      \   setlocal noundofile | set viminfo= |
      \ endif

" -- appearance ----------------------------------------------------------------

set number
set cursorline
set colorcolumn=80
set laststatus=2
set showmatch                             " jump to the matching bracket
set listchars=eol:$,tab:>-,space:.,trail:~,extends:>,precedes:<

if has('termguicolors') && $COLORTERM =~# '^\(truecolor\|24bit\)$'
  set termguicolors
endif

" A transparent background shows the sprites that Ghostty draws behind the text.
" On it, Catppuccin's own status line and line numbers are hard to see
autocmd vimrc ColorScheme * highlight Normal ctermbg=NONE guibg=NONE
autocmd vimrc ColorScheme catppuccin
      \ highlight StatusLine ctermbg=237 guibg=#313244 |
      \ highlight LineNr ctermfg=243 guifg=#6c7086

" Catppuccin Mocha, like tmux/.tmux.conf. Vim includes it since 9.1.2111
set background=dark
try
  colorscheme catppuccin
catch /E185:/
  silent! colorscheme habamax
endtry

" In a diff, the cursor line would hide which characters differ. OptionSet does
" not run for vimdiff, which sets 'diff' while Vim starts
if &diff
  set cursorlineopt=number
endif
autocmd vimrc OptionSet diff
      \ let &l:cursorlineopt = v:option_new ? 'number' : 'both'

" A bar in insert mode, an underline in replace mode, and otherwise a block. The
" cursor that is set in the terminal comes back while Vim is not on the screen
let &t_SI = "\<Esc>[5 q"
let &t_SR = "\<Esc>[3 q"
let &t_EI = "\<Esc>[1 q"
let &t_ti .= &t_EI
let &t_te .= "\<Esc>[0 q"

" -- text ----------------------------------------------------------------------

" 2 spaces, like editor.tabSize in .vscode/settings.json. The file type changes
" it where the language has its own rule, such as Python, Go, and Makefiles
set expandtab shiftwidth=2 softtabstop=-1
set tabstop=4
set autoindent
set copyindent                            " a new line copies tabs as tabs
autocmd vimrc FileType python setlocal textwidth=79

" A file keeps its tabs when more of its lines start with a tab than with spaces
autocmd vimrc BufReadPost *
      \ if searchcount({'pattern': '^\t', 'maxcount': 0}).total
      \     > searchcount({'pattern': '^  ', 'maxcount': 0}).total |
      \   setlocal noexpandtab shiftwidth=0 softtabstop=0 |
      \ endif
" In a .tsv file, tabs separate the columns
autocmd vimrc BufRead,BufNewFile *.tsv setlocal noexpandtab softtabstop=0

" Vim has no indentation rules for Nix and TOML. A line after an open bracket
" gets one more level, and a line that starts with a closing bracket one less.
" With the default indentkeys, a `#` before a line would also move that line
if has('eval')
  function! s:BracketIndent() abort
    let l:above = prevnonblank(v:lnum - 1)
    return indent(l:above)
          \ + (getline(l:above) =~# '[[({]\s*\(#.*\)\?$' ? shiftwidth() : 0)
          \ - (getline(v:lnum) =~# '^\s*[])}]' ? shiftwidth() : 0)
  endfunction
  autocmd vimrc FileType nix,toml
        \ setlocal indentexpr=s:BracketIndent() indentkeys=0},0),0],!^F,o,O

  " A typed `:` lines up a YAML key with the keys above it. In a block of text,
  " such as `run: |`, that must not move a line to the left. An empty line and a
  " typed `-`, which starts the next item of a list, still follow the YAML rules
  function! s:YamlIndent() abort
    let l:indent = getline(v:lnum) =~# '^\s*-\?$' ? 0 : indent(v:lnum)
    while l:indent > 0 && search('^ \{,' . (l:indent - 1) . '}\S', 'bW')
      if getline('.') =~# '\s[|>][-+0-9]*\%(\s\+#.*\)\?\s*$'
        return max([indent(v:lnum), GetYAMLIndent(v:lnum)])
      endif
      let l:indent = indent('.')
    endwhile
    return GetYAMLIndent(v:lnum)
  endfunction
  " In Vim 9.1.0676 and older, a typed `#` moves the line too
  autocmd vimrc FileType yaml setlocal indentexpr=s:YamlIndent() indentkeys-=0#
endif

" Enter and o in a comment start a line without a comment sign
autocmd vimrc FileType * setlocal formatoptions-=r formatoptions-=o

set foldmethod=indent
set foldlevelstart=999

set spelllang=en,cjk                      " cjk: don't mark Chinese as an error

" -- search --------------------------------------------------------------------

set hlsearch
set ignorecase
set smartcase                             " a capital letter makes case count

" -- clipboard -----------------------------------------------------------------

" The Vim of NixOS has no clipboard support, so the registers + and * go through
" wl-clipboard
if !has('clipboard') && has('clipboard_provider')
      \ && !empty($WAYLAND_DISPLAY) && executable('wl-copy')
  function! s:Copy(register, type, lines) abort
    let l:end = a:type ==# 'V' ? [''] : []
    silent let l:error = system('wl-copy --type text/plain', a:lines + l:end)
    if v:shell_error
      echohl ErrorMsg | echomsg 'Not copied:' trim(l:error) | echohl None
    endif
  endfunction

  function! s:Paste(register) abort
    silent let l:text = system('wl-paste --no-newline --type text')
    if v:shell_error
      return ['v', []]
    endif
    let l:lines = split(l:text, "\n", 1)
    if len(l:lines) > 1 && empty(l:lines[-1])
      return ['V', l:lines[:-2]]
    endif
    return ['v', l:lines]
  endfunction

  let v:clipproviders['wl_clipboard'] = {
        \ 'copy': {'+': function('s:Copy'), '*': function('s:Copy')},
        \ 'paste': {'+': function('s:Paste'), '*': function('s:Paste')},
        \ }
  set clipmethod=wl_clipboard
endif

" -- keys ----------------------------------------------------------------------

nnoremap <leader>w :write<CR>
nnoremap <leader>q :quit<CR>
nnoremap <silent> <leader>/ :nohlsearch<CR>

" Copy to the clipboard and paste from it. Where Vim has no clipboard, `"+`
" would fail and the keys after it would change the file, so use the default
" register
if has('clipboard') || exists('*s:Copy')
  nnoremap <leader>y "+y
  xnoremap <leader>y "+y
  nnoremap <leader>p "+p
  xnoremap <leader>p "+p
else
  nnoremap <leader>y y
  xnoremap <leader>y y
  nnoremap <leader>p p
  xnoremap <leader>p p
endif

" Move between windows, with the keys that move between tmux panes
nnoremap <leader>h <C-W>h
nnoremap <leader>j <C-W>j
nnoremap <leader>k <C-W>k
nnoremap <leader>l <C-W>l

" Tabs
nnoremap <C-T>c :tabnew<CR>
nnoremap <C-T>k :tabclose<CR>
nnoremap <C-T>o :tabnew<Space>
nnoremap <C-H> gT
nnoremap <C-L> gt
nnoremap <C-Left> gT
nnoremap <C-Right> gt

" Toggles
nnoremap <F2> :set spell! spell?<CR>
nnoremap <silent> <F3> :call <SID>CycleCursorHighlight()<CR>
nnoremap <F4> :set number! number?<CR>
nnoremap <F7> :set list! list?<CR>
nnoremap \p :set paste! paste?<CR>

" Tabs to spaces, and CRLF to LF
nnoremap <F8> :set expandtab <Bar> retab<CR>
nnoremap <F9> :set fileformat=unix <Bar> keeppatterns %s/\r//ge<CR>

" gcc comments a line, gc a selection or a motion
silent! packadd! comment

" Highlight the cursor line, the column, both, or neither
function! s:CycleCursorHighlight() abort
  let l:next = (&cursorline + 2 * &cursorcolumn + 1) % 4
  let &cursorline = l:next % 2
  let &cursorcolumn = l:next / 2
endfunction

" F5 runs the file, or the selected lines, in the buffers of these files only
function! s:MapRun(interpreter) abort
  execute 'nnoremap <buffer> <F5> :%write !clear;' a:interpreter . '<CR>'
  execute 'xnoremap <buffer> <F5> :write !clear;' a:interpreter . '<CR>'
endfunction

autocmd vimrc BufRead,BufNewFile *.cvc3 call s:MapRun('cvc3')
autocmd vimrc BufRead,BufNewFile *.cvcl call s:MapRun('cvcl')
autocmd vimrc BufRead,BufNewFile *.pl call s:MapRun('perl')
autocmd vimrc BufRead,BufNewFile *.py call s:MapRun('python3')
autocmd vimrc BufRead,BufNewFile *.rb call s:MapRun('ruby')
autocmd vimrc BufRead,BufNewFile *.sh call s:MapRun('sh')

" -- binary files --------------------------------------------------------------

" Show *.bin files as hex and write them back as binary. Undo can go back to the
" bytes themselves, so `xxd -r` runs only when the buffer holds hex text
augroup Binary
  au!
  au BufReadPre  *.bin setlocal binary noundofile
  au BufReadPost *.bin if &bin | %!xxd
  au BufReadPost *.bin set ft=xxd | endif
  au BufWritePre *.bin if &bin && search('^\x\{8}: ', 'cnw') | %!xxd -r
  au BufWritePre *.bin endif
  au BufWritePost *.bin if &bin | %!xxd
  au BufWritePost *.bin set nomod | endif
augroup END
