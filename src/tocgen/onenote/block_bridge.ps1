param([ValidateSet('available','create','open')][string]$Action)
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'Stop'
try {
    $one = New-Object -ComObject OneNote.Application
    if ($Action -eq 'available') {
        @{ok=$true; available=$true} | ConvertTo-Json -Compress
        exit 0
    }
    $request = [Console]::In.ReadToEnd() | ConvertFrom-Json
    $path = [System.IO.Path]::GetFullPath($request.path)
    # An existing file is always opened, never rewritten, even after ledger loss.
    $create = $Action -eq 'create' -and -not (Test-Path -LiteralPath $path)
    if (-not $create -and -not (Test-Path -LiteralPath $path)) { throw 'OneNote 分区文件不存在' }
    $sid = ''
    $one.OpenHierarchy($path, '', [ref]$sid, $(if ($create) {3} else {0}))
    $hierarchy = ''
    $one.GetHierarchy($sid, 4, [ref]$hierarchy)
    [xml]$tree = $hierarchy
    $ns = New-Object System.Xml.XmlNamespaceManager($tree.NameTable)
    $ns.AddNamespace('one', 'http://schemas.microsoft.com/office/onenote/2013/onenote')
    $first = $tree.SelectSingleNode('//one:Page', $ns)
    $pageId = if ($first) { $first.ID } else { '' }
    if ($create) {
        if (-not $pageId) { $one.CreateNewPage($sid, [ref]$pageId, 0) }
        $uri = 'http://schemas.microsoft.com/office/onenote/2013/onenote'
        $xml = New-Object System.Xml.XmlDocument
        $page = $xml.CreateElement('one', 'Page', $uri)
        $page.SetAttribute('ID', $pageId)
        [void]$xml.AppendChild($page)
        $title = $xml.CreateElement('one', 'Title', $uri)
        $oe = $xml.CreateElement('one', 'OE', $uri)
        $t = $xml.CreateElement('one', 'T', $uri)
        [void]$t.AppendChild($xml.CreateCDataSection([string]$request.title))
        [void]$oe.AppendChild($t); [void]$title.AppendChild($oe); [void]$page.AppendChild($title)
        Add-Type -AssemblyName System.Drawing
        $y = 90.0
        $index = 0
        foreach ($imagePath in $request.images) {
            $part = $request.layout[$index]
            $index++
            if ($part.link) {
                $outline = $xml.CreateElement('one','Outline',$uri)
                $pos = $xml.CreateElement('one','Position',$uri)
                $pos.SetAttribute('x','36')
                $pos.SetAttribute('y',$y.ToString([Globalization.CultureInfo]::InvariantCulture))
                [void]$outline.AppendChild($pos)
                $children = $xml.CreateElement('one','OEChildren',$uri)
                $line = $xml.CreateElement('one','OE',$uri)
                $text = $xml.CreateElement('one','T',$uri)
                $caption = [System.Net.WebUtility]::HtmlEncode([string]$part.caption)
                $url = [System.Net.WebUtility]::HtmlEncode([string]$part.link)
                [void]$text.AppendChild($xml.CreateCDataSection(('<a href="{0}">{1}</a>' -f $url,$caption)))
                [void]$line.AppendChild($text)
                [void]$children.AppendChild($line)
                [void]$outline.AppendChild($children)
                [void]$page.AppendChild($outline)
                $y += 30
            }
            $bitmap = [System.Drawing.Image]::FromFile($imagePath)
            try { $height = 560.0 * $bitmap.Height / $bitmap.Width } finally { $bitmap.Dispose() }
            $image = $xml.CreateElement('one', 'Image', $uri)
            $image.SetAttribute('format','png'); $image.SetAttribute('isPrintOut','true'); $image.SetAttribute('backgroundImage','true')
            $position = $xml.CreateElement('one', 'Position', $uri)
            $position.SetAttribute('x','36'); $position.SetAttribute('y',$y.ToString([Globalization.CultureInfo]::InvariantCulture)); $position.SetAttribute('z','0')
            $size = $xml.CreateElement('one', 'Size', $uri)
            $size.SetAttribute('width','560'); $size.SetAttribute('height',$height.ToString([Globalization.CultureInfo]::InvariantCulture))
            $data = $xml.CreateElement('one', 'Data', $uri)
            $data.InnerText = [Convert]::ToBase64String([IO.File]::ReadAllBytes($imagePath))
            [void]$image.AppendChild($position); [void]$image.AppendChild($size); [void]$image.AppendChild($data)
            [void]$page.AppendChild($image)
            $y += $height + [double]$part.gap
        }
        $one.UpdatePageContent($xml.OuterXml)
    }
    $focused = $false
    if ($pageId -and $request.focus) {
        try {
            $raw = ''
            $one.GetPageContent($pageId, [ref]$raw, 0)
            [xml]$doc = $raw
            foreach ($outline in $doc.SelectNodes('//one:Outline', $ns)) {
                $html = [System.Net.WebUtility]::HtmlDecode($outline.InnerText)
                if ($outline.objectID -and $html.Contains(('href="{0}"' -f $request.focus))) {
                    $one.NavigateTo($pageId, [string]$outline.objectID, $false)
                    $focused = $true
                    break
                }
            }
        } catch { $focused = $false }
    }
    if ($pageId -and -not $focused) { $one.NavigateTo($pageId, '', $false) }
    @{ok=$true; one_path=$path; page_id=$pageId; focused=$focused} | ConvertTo-Json -Compress
} catch {
    @{ok=$false; available=$false; error=('桌面 OneNote 不可用或操作失败：' + $_.Exception.Message)} | ConvertTo-Json -Compress
    exit 1
}
