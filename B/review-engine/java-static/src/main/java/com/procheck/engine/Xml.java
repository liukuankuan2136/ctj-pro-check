package com.procheck.engine;

import java.io.StringReader;
import java.util.*;
import java.util.regex.Pattern;
import javax.xml.XMLConstants;
import javax.xml.parsers.SAXParserFactory;
import org.xml.sax.*;
import org.xml.sax.helpers.DefaultHandler;

final class Xml {
    private static final Pattern ATTRIBUTE = Pattern.compile("\\s([^\\s=]+)\\s*=\\s*(['\"])(.*?)\\2", Pattern.DOTALL);

    static final class Node {
        final String name;
        final String namespace;
        private final Node parent;
        private final Map<String, String> namespaces;
        final int line;
        int bodyLine;
        int end;
        final Map<String, String> attributes = new HashMap<>();
        final Map<String, Integer> attributeLines = new HashMap<>();
        final List<Node> children = new ArrayList<>();
        final StringBuilder text = new StringBuilder();

        Node(String name, String namespace, int line, Node parent, Map<String, String> namespaces) {
            this.name = name;
            this.namespace = namespace;
            this.line = line;
            this.parent = parent;
            this.namespaces = namespaces;
        }
        Optional<Node> child(String key) { return children.stream().filter(n -> n.name.equals(key)).findFirst(); }
        List<Node> children(String key) { return children.stream().filter(n -> n.name.equals(key)).toList(); }
        String value(String key) { return child(key).map(n -> n.text.toString().strip()).orElse(null); }
        int attributeLine(String key) { return attributeLines.getOrDefault(key, line); }
        String namespaceFor(String prefix) {
            for (Node node = this; node != null; node = node.parent) {
                if (node.namespaces.containsKey(prefix)) {
                    return node.namespaces.get(prefix);
                }
            }
            return null;
        }
    }

    static Node parse(String text) {
        try {
            String source = Review.normalize(text);
            var lineStarts = new ArrayList<Integer>();
            lineStarts.add(0);
            for (int i = 0; i < source.length(); i++) if (source.charAt(i) == '\n') lineStarts.add(i + 1);
            var factory = SAXParserFactory.newInstance();
            factory.setNamespaceAware(true);
            factory.setFeature(XMLConstants.FEATURE_SECURE_PROCESSING, true);
            factory.setFeature("http://xml.org/sax/features/external-general-entities", false);
            factory.setFeature("http://xml.org/sax/features/external-parameter-entities", false);
            factory.setFeature("http://apache.org/xml/features/nonvalidating/load-external-dtd", false);
            var parser = factory.newSAXParser();
            parser.setProperty(XMLConstants.ACCESS_EXTERNAL_DTD, "");
            parser.setProperty(XMLConstants.ACCESS_EXTERNAL_SCHEMA, "");
            var reader = parser.getXMLReader();
            var handler = new DefaultHandler() {
                final Deque<Node> stack = new ArrayDeque<>();
                final Map<String, String> declarations = new HashMap<>();
                Locator locator;
                Node root;
                @Override public void setDocumentLocator(Locator locator) { this.locator = locator; }
                @Override public void startPrefixMapping(String prefix, String uri) {
                    declarations.put(prefix, uri);
                }
                @Override public void startElement(String uri, String local, String q, Attributes attrs) {
                    int offset = lineStarts.get(locator.getLineNumber() - 1) + locator.getColumnNumber() - 2;
                    int start = source.lastIndexOf('<', offset);
                    int index = Collections.binarySearch(lineStarts, start);
                    Node node = new Node(local, uri, index >= 0 ? index + 1 : -index - 1, stack.peek(),
                            Map.copyOf(declarations));
                    declarations.clear();
                    node.bodyLine = locator.getLineNumber();
                    if (start >= 0 && offset < source.length()) {
                        var attributes = ATTRIBUTE.matcher(source.substring(start, offset + 1));
                        while (attributes.find()) {
                            int position = Collections.binarySearch(lineStarts, start + attributes.start(1));
                            node.attributeLines.put(attributes.group(1), position >= 0 ? position + 1 : -position - 1);
                        }
                    }
                    for (int i = 0; i < attrs.getLength(); i++) node.attributes.put(attrs.getLocalName(i), attrs.getValue(i));
                    if (stack.isEmpty()) root = node;
                    else stack.peek().children.add(node);
                    stack.push(node);
                }
                @Override public void characters(char[] ch, int start, int length) { stack.peek().text.append(ch, start, length); }
                @Override public void endElement(String uri, String local, String q) { stack.pop().end = locator.getLineNumber(); }
                @Override public void skippedEntity(String name) throws SAXException {
                    throw new SAXException("外部 XML 实体不能静态读取：" + name);
                }
                @Override public void error(SAXParseException e) throws SAXException { throw e; }
                @Override public void fatalError(SAXParseException e) throws SAXException { throw e; }
            };
            reader.setContentHandler(handler);
            reader.setErrorHandler(handler);
            reader.setEntityResolver((publicId, systemId) -> new InputSource(new StringReader("")));
            reader.parse(new InputSource(new StringReader(Review.normalize(text))));
            return handler.root;
        } catch (Exception e) {
            throw new IllegalArgumentException("XML 解析失败：" + e.getMessage(), e);
        }
    }
}
